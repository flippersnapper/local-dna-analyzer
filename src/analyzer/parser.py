from __future__ import annotations

import contextlib
import csv
import gzip
import io
import itertools
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import AbstractSet, BinaryIO, Dict, Iterable, Iterator, List, Optional, Set, Tuple

MAX_UNCOMPRESSED_BYTES = 250 * 1024 * 1024

_EXPECTED_4COL_RSID = frozenset(("RSID", "SNP", "MARKER", "NAME", "ID"))
_EXPECTED_4COL_CHR = frozenset(("CHROMOSOME", "CHR", "CHROM"))
_EXPECTED_4COL_POS = frozenset(("POSITION", "POS", "BP"))
_EXPECTED_4COL_RES = frozenset(("RESULT", "GENOTYPE", "CALL", "ALLELES"))

_CLEAN_TABLE = str.maketrans("", "", '"\r\n \t')
_VALID_ALLELES = frozenset(("A", "C", "G", "T", "I", "D"))
_MISSING_CHARS = frozenset(("-", "0", "?", "N"))
_INDEL_CANONICAL = frozenset(("I", "D", "II", "DD", "DI"))
_BUILD38_MARKERS = ("build 38", "build38", "grch38", "hg38")
_BUILD37_MARKERS = ("build 37", "build37", "grch37", "hg19")

# Verified GRCh37 vs GRCh38 coordinates for landmark curated SNPs
_BUILD_LANDMARKS: Dict[str, Tuple[int, int]] = {
    "rs4988235": (136608646, 135851076),
    "rs1801133": (11856378, 11796321),
    "rs429358": (45411941, 44908684),
    "rs7412": (45412079, 44908822),
    "rs7903146": (114758349, 112998590),
    "rs6025": (169519049, 169549811),
}

_CHROM_MAP: Dict[str, str] = {
    "23": "X",
    "24": "Y",
    "25": "XY",
    "26": "MT",
    "M": "MT",
}

_ARCHIVE_ALLOWED_EXTS = (
    ".vcf.gz",
    ".txt.gz",
    ".csv.gz",
    ".tsv.gz",
    ".csv",
    ".txt",
    ".tsv",
    ".vcf",
)


def _build_genotype_luts() -> Tuple[Dict[str, Optional[str]], Dict[str, str]]:
    """Return (public_lut, fast_stream_lut).

    In `fast_stream_lut`, called genotypes map to canonical strings, no-calls map to
    empty string `""`, and unrecognized tokens are absent (`None` on `.get()`).
    """
    base_map: Dict[str, Optional[str]] = {}
    for token in ("", "-", "--", "0", "00", "?", "??", "NC", "N", "NN"):
        base_map[token] = None
        base_map[token.lower()] = None

    bases = ("A", "C", "G", "T")
    for b1 in bases:
        base_map[b1] = b1
        base_map[b1.lower()] = b1
        for b2 in bases:
            pair = b1 + b2
            canonical = pair if b1 <= b2 else b2 + b1
            base_map[pair] = canonical
            base_map[pair.lower()] = canonical
            base_map[b1.lower() + b2] = canonical
            base_map[b1 + b2.lower()] = canonical

    indel_tokens = {
        "I": "I",
        "D": "D",
        "II": "II",
        "DD": "DD",
        "ID": "DI",
        "DI": "DI",
    }
    for raw_indel, canonical in indel_tokens.items():
        base_map[raw_indel] = canonical
        base_map[raw_indel.lower()] = canonical

    public_lut: Dict[str, Optional[str]] = {}
    fast_lut: Dict[str, str] = {}
    for key, val in base_map.items():
        quoted = f'"{key}"'
        fast_val = "" if val is None else val
        for raw_key in (
            key,
            key + "\n",
            key + "\r\n",
            quoted,
            quoted + "\n",
            quoted + "\r\n",
        ):
            public_lut[raw_key] = val
            fast_lut[raw_key] = fast_val
    return public_lut, fast_lut


_GENOTYPE_LUT, _FAST_GT_LUT = _build_genotype_luts()


@dataclass(frozen=True)
class CalledVariant:
    rsid: str
    chromosome: str
    position: int
    raw_result: str
    normalized_result: str


@dataclass(frozen=True)
class ScanStats:
    total_rows: int
    called_rows: int
    no_call_rows: int
    indel_rows: int
    malformed_rows: int
    parse_seconds: float
    build_warning: Optional[str]
    detected_format: str = "MyHeritage / FTDNA CSV"
    detected_build: str = "GRCh37"
    discordant_duplicates: int = 0


@dataclass
class ScanResult:
    stats: ScanStats
    matched_calls: Dict[str, CalledVariant]
    discordant_rsids: Set[str] = field(default_factory=set)


class _BoundedBinaryReader(io.RawIOBase):
    """Wraps a binary stream to abort decompression if size exceeds `max_bytes`."""

    def __init__(self, inner: BinaryIO, max_bytes: int = MAX_UNCOMPRESSED_BYTES) -> None:
        self._inner = inner
        self._max_bytes = max_bytes
        self._read_bytes = 0

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        chunk = self._inner.read(size)
        if chunk:
            self._read_bytes += len(chunk)
            if self._read_bytes > self._max_bytes:
                raise ValueError(
                    f"Decompressed DNA file exceeds {self._max_bytes // (1024 * 1024)} MB local safety limit."
                )
        return chunk

    def readinto(self, b: bytearray) -> int:  # type: ignore[override]
        data = self.read(len(b))
        n = len(data)
        b[:n] = data
        return n

    def close(self) -> None:
        try:
            self._inner.close()
        finally:
            super().close()


def normalize_genotype(raw: str) -> Optional[str]:
    """Normalize a raw genotype call.

    Returns:
        None for missing/no-call genotypes (`--`, `00`, empty, etc.).
        Canonical sorted 1- or 2-character string for valid calls (`TC` -> `CT`, `ID` -> `DI`).
        `"INVALID"` for unrecognized non-empty genotype tokens.
    """
    if raw in _GENOTYPE_LUT:
        return _GENOTYPE_LUT[raw]

    cleaned = raw.translate(_CLEAN_TABLE).upper()
    if cleaned in _GENOTYPE_LUT:
        return _GENOTYPE_LUT[cleaned]
    if not cleaned or cleaned == "NC" or set(cleaned) <= _MISSING_CHARS:
        return None
    if len(cleaned) in (1, 2) and set(cleaned) <= _VALID_ALLELES:
        if len(cleaned) == 2 and cleaned[0] > cleaned[1]:
            return cleaned[1] + cleaned[0]
        return cleaned
    return "INVALID"


def normalize_chromosome(raw_chrom: str) -> str:
    """Normalize chromosome names (strip `chr`, map numeric sex/MT codes)."""
    chrom = raw_chrom.strip().upper()
    if chrom.startswith("CHR"):
        chrom = chrom[3:]
    return _CHROM_MAP.get(chrom, chrom)


def _match_header_cols(cols: List[str], sep: str) -> Optional[Tuple[str, str]]:
    """Return (internal_format_key, human_label) if `cols` is a known DNA header."""
    norm = [c.strip().strip('"').upper() for c in cols]
    if len(norm) == 4:
        if (
            norm[0] in _EXPECTED_4COL_RSID
            and norm[1] in _EXPECTED_4COL_CHR
            and norm[2] in _EXPECTED_4COL_POS
            and norm[3] in _EXPECTED_4COL_RES
        ):
            if sep == "\t":
                return ("tsv_4col", "23andMe / 4-Column TSV")
            return ("csv_4col", "MyHeritage / FTDNA CSV")
    if len(norm) == 5:
        if (
            norm[0] in _EXPECTED_4COL_RSID
            and norm[1] in _EXPECTED_4COL_CHR
            and norm[2] in _EXPECTED_4COL_POS
            and norm[3] in ("ALLELE1", "A1", "ALLELE_1")
            and norm[4] in ("ALLELE2", "A2", "ALLELE_2")
        ):
            if sep == "\t":
                return ("split_5col_tsv", "AncestryDNA / 5-Column Split-Allele TSV")
            return ("split_5col_csv", "5-Column Split-Allele CSV")
    return None


def _sniff_headerless_row(line: str) -> Optional[Tuple[str, str]]:
    """Detect headerless DNA data rows (TSV/CSV 4-col or 5-col)."""
    if "\t" in line:
        parts = [p.strip().strip('"') for p in line.rstrip("\r\n").split("\t")]
        if len(parts) == 4 and parts[2].isdigit() and normalize_genotype(parts[3]) != "INVALID":
            return ("tsv_4col", "23andMe / 4-Column TSV")
        if (
            len(parts) == 5
            and parts[2].isdigit()
            and normalize_genotype(parts[3] + parts[4]) != "INVALID"
        ):
            return ("split_5col_tsv", "AncestryDNA / 5-Column Split-Allele TSV")
    elif "," in line:
        parts = [p.strip().strip('"') for p in line.rstrip("\r\n").split(",")]
        if (
            len(parts) == 4
            and parts[2].isdigit()
            and parts[0].lower().startswith(("rs", "i", "vg", "gsa"))
            and normalize_genotype(parts[3]) != "INVALID"
        ):
            return ("csv_4col", "MyHeritage / FTDNA CSV")
        if (
            len(parts) == 5
            and parts[2].isdigit()
            and parts[0].lower().startswith(("rs", "i", "vg", "gsa"))
            and normalize_genotype(parts[3] + parts[4]) != "INVALID"
        ):
            return ("split_5col_csv", "5-Column Split-Allele CSV")
    return None


def _decode_vcf_genotype(
    ref: str,
    alts: List[str],
    gt_token: str,
) -> Tuple[Optional[str], str]:
    """Decode a VCF `GT` field into `(normalized_genotype, raw_result)`.

    Returns `(None, raw)` for no-calls (`./.`) and `("INVALID", raw)` for unsupported alleles.
    """
    sep = "/" if "/" in gt_token else ("|" if "|" in gt_token else None)
    if sep is None:
        idx_tokens = [gt_token]
    else:
        idx_tokens = gt_token.split(sep)

    if any(t in (".", "") for t in idx_tokens):
        return (None, gt_token)

    alleles_seq = [ref] + alts
    chosen: List[str] = []
    for tok in idx_tokens:
        if not tok.isdigit():
            return ("INVALID", gt_token)
        idx = int(tok)
        if idx >= len(alleles_seq):
            return ("INVALID", gt_token)
        chosen.append(alleles_seq[idx].upper())

    if len(chosen) not in (1, 2):
        return ("INVALID", gt_token)

    # Single-nucleotide substitution path
    if all(len(a) == 1 and a in ("A", "C", "G", "T") for a in chosen):
        raw_res = "".join(chosen)
        return (normalize_genotype(raw_res), raw_res)

    # Indel path: map against primary ref/alt length difference to match Illumina I/D
    if len(alts) >= 1 and len(ref) != len(alts[0]):
        ref_u = ref.upper()
        alt_u = alts[0].upper()
        is_deletion = len(ref_u) > len(alt_u)
        mapped: List[str] = []
        for a in chosen:
            if a == ref_u:
                mapped.append("I" if is_deletion else "D")
            elif a == alt_u:
                mapped.append("D" if is_deletion else "I")
            else:
                return ("INVALID", gt_token)
        raw_res = "".join(mapped)
        return (normalize_genotype(raw_res), raw_res)

    return ("INVALID", gt_token)


def scan_dna_stream(
    lines: Iterable[str],
    target_rsids: Optional[AbstractSet[str]] = None,
    target_positions: Optional[Dict[Tuple[str, int], str]] = None,
) -> ScanResult:
    """Stream-parse consumer DNA downloads (MyHeritage, 23andMe, AncestryDNA, FTDNA, VCF).

    When `target_rsids` is provided, only matching RSIDs are retained in memory while
    still validating and counting every row in the stream.
    """
    t_start = time.perf_counter()
    fmt = ""
    detected_format = ""
    comment_build38 = False
    comment_build37 = False
    pending_first_line: Optional[str] = None

    total_rows = 0
    called_rows = 0
    no_call_rows = 0
    indel_rows = 0
    malformed_rows = 0
    matched_calls: Dict[str, CalledVariant] = {}
    discordant_rsids: Set[str] = set()

    clean_table = _CLEAN_TABLE
    fast_lut = _FAST_GT_LUT
    indel_set = _INDEL_CANONICAL
    chrom_map = _CHROM_MAP
    build38_markers = _BUILD38_MARKERS
    build37_markers = _BUILD37_MARKERS

    line_iter = iter(lines)
    first_line = True

    # Phase 1: consume leading comments/blank lines and detect provider format & header.
    for line in line_iter:
        if first_line:
            first_line = False
            if line.startswith("\ufeff"):
                line = line[1:]

        stripped = line.lstrip()
        if not stripped:
            continue

        if stripped[0] == "#":
            low = stripped.lower()
            if stripped.startswith("#CHROM\t") or stripped.startswith("#CHROM "):
                cols = stripped.rstrip("\r\n").split("\t")
                if len(cols) < 10:
                    raise ValueError(
                        "VCF file is missing FORMAT and sample genotype columns "
                        "(sites-only VCF files contain no personal genotypes)."
                    )
                fmt = "vcf"
                detected_format = "VCF (Whole-Genome / Exome)"
                break

            # 23andMe / AncestryDNA sometimes put the column header on a `#`-commented line
            after_hash = stripped.lstrip("#").strip()
            if "\t" in after_hash:
                matched = _match_header_cols(after_hash.split("\t"), "\t")
                if matched is not None:
                    fmt, detected_format = matched
                    break
            elif "," in after_hash:
                matched = _match_header_cols(after_hash.split(","), ",")
                if matched is not None:
                    fmt, detected_format = matched
                    break

            for marker in build38_markers:
                if marker in low:
                    comment_build38 = True
                    break
            for marker in build37_markers:
                if marker in low:
                    comment_build37 = True
                    break
            continue

        if "\t" in stripped:
            matched = _match_header_cols(stripped.rstrip("\r\n").split("\t"), "\t")
            if matched is not None:
                fmt, detected_format = matched
                break

        if "," in stripped:
            csv_cols = stripped.translate(clean_table).split(",")
            matched = _match_header_cols(csv_cols, ",")
            if matched is not None:
                fmt, detected_format = matched
                break

        sniffed = _sniff_headerless_row(stripped)
        if sniffed is not None:
            fmt, detected_format = sniffed
            pending_first_line = stripped
            break

        raise ValueError(
            "Unrecognized DNA file header. Supported formats: MyHeritage/FTDNA CSV "
            "(RSID,CHROMOSOME,POSITION,RESULT), 23andMe TSV, AncestryDNA 5-column TSV, "
            "or VCF (#CHROM\\tPOS\\tID\\tREF\\tALT...)."
        )

    if not fmt:
        raise ValueError(
            "Missing DNA data header. Expected MyHeritage CSV, 23andMe TSV, "
            "AncestryDNA 5-column TSV, or VCF."
        )

    data_iter: Iterable[str] = (
        itertools.chain((pending_first_line,), line_iter)
        if pending_first_line is not None
        else line_iter
    )

    def _record_call(rsid_low: str, chrom: str, pos: int, raw_res: str, norm_gt: str) -> None:
        prev = matched_calls.get(rsid_low)
        if prev is not None and prev.normalized_result != norm_gt:
            discordant_rsids.add(rsid_low)
        matched_calls[rsid_low] = CalledVariant(
            rsid=rsid_low,
            chromosome=chrom,
            position=pos,
            raw_result=raw_res,
            normalized_result=norm_gt,
        )

    # Phase 2: format-specific high-speed streaming loops
    if fmt == "csv_4col":
        targets_both: Optional[Set[str]] = None
        if target_rsids is not None:
            targets_both = set(target_rsids)
            targets_both.update(f'"{r}"' for r in target_rsids)

        for line in data_iter:
            if not line or line == "\n" or line == "\r\n":
                continue
            if line[0] == "#":
                continue

            parts = line.split(",")
            if len(parts) == 4:
                rsid, chrom_str, pos_str, raw_res = parts
                norm_gt = fast_lut.get(raw_res)
                if norm_gt is not None and rsid and pos_str:
                    pos_clean = (
                        pos_str[1:-1]
                        if len(pos_str) >= 2 and pos_str[0] == '"' and pos_str[-1] == '"'
                        else pos_str
                    )
                    if not pos_clean.isdigit() or rsid == '""':
                        if " " in line or "\t" in line:
                            parts = line.translate(clean_table).split(",")
                            if len(parts) != 4:
                                total_rows += 1
                                malformed_rows += 1
                                continue
                            rsid, chrom_str, pos_clean, raw_res = parts
                            if not rsid or not pos_clean.isdigit():
                                total_rows += 1
                                malformed_rows += 1
                                continue
                        else:
                            total_rows += 1
                            malformed_rows += 1
                            continue

                    total_rows += 1
                    if norm_gt == "":
                        no_call_rows += 1
                        continue

                    called_rows += 1
                    if norm_gt in indel_set:
                        indel_rows += 1

                    if targets_both is not None:
                        if rsid in targets_both:
                            keep = True
                            rsid_low = rsid[1:-1] if rsid[0] == '"' else rsid
                        elif not rsid.islower():
                            rsid_low = rsid.translate(clean_table).lower()
                            keep = rsid_low in targets_both
                        else:
                            continue
                    else:
                        keep = True
                        rsid_low = rsid.translate(clean_table).lower()

                    if keep:
                        chrom = chrom_str.translate(clean_table).upper()
                        if chrom.startswith("CHR"):
                            chrom = chrom[3:]
                        chrom = chrom_map.get(chrom, chrom)
                        clean_raw = raw_res.translate(clean_table).upper()
                        _record_call(rsid_low, chrom, int(pos_clean), clean_raw, norm_gt)
                    continue

                parts = line.translate(clean_table).split(",")
                if len(parts) != 4:
                    total_rows += 1
                    malformed_rows += 1
                    continue
                rsid, chrom_str, pos_clean, raw_res = parts
            else:
                if line.isspace() or line.lstrip().startswith("#"):
                    continue
                try:
                    parsed = next(csv.reader([line]), [])
                except csv.Error:
                    total_rows += 1
                    malformed_rows += 1
                    continue
                if len(parsed) != 4:
                    total_rows += 1
                    malformed_rows += 1
                    continue
                rsid, chrom_str, pos_clean, raw_res = (col.strip() for col in parsed)

            total_rows += 1
            if not rsid or not pos_clean.isdigit():
                malformed_rows += 1
                continue

            fallback_gt = normalize_genotype(raw_res)
            if fallback_gt is None:
                no_call_rows += 1
                continue
            if fallback_gt == "INVALID":
                malformed_rows += 1
                continue

            called_rows += 1
            if fallback_gt in indel_set:
                indel_rows += 1

            rsid_low = rsid.lower()
            if targets_both is None or rsid_low in targets_both:
                chrom = chrom_str.upper()
                if chrom.startswith("CHR"):
                    chrom = chrom[3:]
                chrom = chrom_map.get(chrom, chrom)
                _record_call(rsid_low, chrom, int(pos_clean), raw_res.upper(), fallback_gt)

    elif fmt == "tsv_4col":
        for line in data_iter:
            if not line or line == "\n" or line == "\r\n" or line[0] == "#":
                continue
            parts = line.split("\t")
            if len(parts) != 4:
                if line.isspace() or line.lstrip().startswith("#"):
                    continue
                total_rows += 1
                malformed_rows += 1
                continue

            rsid, chrom_str, pos_str, raw_res = parts
            rsid = rsid.strip().strip('"')
            pos_clean = pos_str.strip().strip('"')
            total_rows += 1
            if not rsid or not pos_clean.isdigit():
                malformed_rows += 1
                continue

            norm_gt = fast_lut.get(raw_res)
            if norm_gt is None:
                norm_gt_opt = normalize_genotype(raw_res)
                if norm_gt_opt is None:
                    no_call_rows += 1
                    continue
                if norm_gt_opt == "INVALID":
                    malformed_rows += 1
                    continue
                norm_gt = norm_gt_opt
            elif norm_gt == "":
                no_call_rows += 1
                continue

            called_rows += 1
            if norm_gt in indel_set:
                indel_rows += 1

            rsid_low = rsid if rsid.islower() else rsid.lower()
            if target_rsids is None or rsid_low in target_rsids:
                chrom = normalize_chromosome(chrom_str.strip('"'))
                clean_raw = raw_res.translate(clean_table).upper()
                _record_call(rsid_low, chrom, int(pos_clean), clean_raw, norm_gt)

    elif fmt in ("split_5col_tsv", "split_5col_csv"):
        sep = "\t" if fmt == "split_5col_tsv" else ","
        for line in data_iter:
            if not line or line == "\n" or line == "\r\n" or line[0] == "#":
                continue
            parts = line.rstrip("\r\n").split(sep)
            if len(parts) != 5:
                if line.isspace() or line.lstrip().startswith("#"):
                    continue
                total_rows += 1
                malformed_rows += 1
                continue

            rsid, chrom_str, pos_str, a1, a2 = (p.strip().strip('"') for p in parts)
            total_rows += 1
            if not rsid or not pos_str.isdigit():
                malformed_rows += 1
                continue

            raw_res = (a1 + a2).upper()
            norm_gt = normalize_genotype(raw_res)
            if norm_gt is None:
                no_call_rows += 1
                continue
            if norm_gt == "INVALID":
                malformed_rows += 1
                continue

            called_rows += 1
            if norm_gt in indel_set:
                indel_rows += 1

            rsid_low = rsid if rsid.islower() else rsid.lower()
            if target_rsids is None or rsid_low in target_rsids:
                chrom = normalize_chromosome(chrom_str)
                _record_call(rsid_low, chrom, int(pos_str), raw_res, norm_gt)

    elif fmt == "vcf":
        for line in data_iter:
            if not line or line == "\n" or line == "\r\n" or line[0] == "#":
                continue
            fields = line.rstrip("\r\n").split("\t")
            if len(fields) < 10:
                if line.isspace() or line.lstrip().startswith("#"):
                    continue
                total_rows += 1
                malformed_rows += 1
                continue

            chrom_raw, pos_str, vid, ref, alt_str, _q, _flt, _info, fmt_str, sample_str = fields[:10]
            total_rows += 1
            if not pos_str.isdigit():
                malformed_rows += 1
                continue

            if fmt_str == "GT" or fmt_str.startswith("GT:"):
                gt_token = sample_str.split(":", 1)[0]
            else:
                fmt_parts = fmt_str.split(":")
                if "GT" not in fmt_parts:
                    malformed_rows += 1
                    continue
                gt_idx = fmt_parts.index("GT")
                sample_parts = sample_str.split(":")
                if gt_idx >= len(sample_parts):
                    malformed_rows += 1
                    continue
                gt_token = sample_parts[gt_idx]

            alts = [] if alt_str == "." else alt_str.split(",")
            norm_gt_opt, raw_res = _decode_vcf_genotype(ref, alts, gt_token)
            if norm_gt_opt is None:
                no_call_rows += 1
                continue
            if norm_gt_opt == "INVALID":
                malformed_rows += 1
                continue

            called_rows += 1
            if norm_gt_opt in indel_set:
                indel_rows += 1

            chrom = normalize_chromosome(chrom_raw)
            pos_int = int(pos_str)
            rsid_low = ""
            if vid and vid != ".":
                for tok in vid.split(";"):
                    if tok.lower().startswith("rs"):
                        rsid_low = tok.lower()
                        break
            if not rsid_low and target_positions is not None:
                rsid_low = target_positions.get((chrom, pos_int), "")
            if not rsid_low and vid and vid != ".":
                rsid_low = vid.lower()

            if rsid_low and (target_rsids is None or rsid_low in target_rsids):
                _record_call(rsid_low, chrom, pos_int, raw_res, norm_gt_opt)

    # Coordinate-based genome build auto-detection
    grch37_hits = 0
    grch38_hits = 0
    for lm_rsid, (pos37, pos38) in _BUILD_LANDMARKS.items():
        call = matched_calls.get(lm_rsid)
        if call is not None:
            if call.position == pos37:
                grch37_hits += 1
            elif call.position == pos38:
                grch38_hits += 1

    build_warning: Optional[str] = None
    if grch38_hits > grch37_hits or (comment_build38 and grch37_hits == 0):
        detected_build = "GRCh38"
        build_warning = (
            "GRCh38 (build 38) coordinates detected. Curated rsID forward (+) strand "
            "matches still apply, while GRCh37 ClinVar coordinate checks may differ; "
            "verify coordinates before interpreting results."
        )
    elif grch37_hits > 0 or comment_build37:
        detected_build = "GRCh37"
        if comment_build38:
            build_warning = (
                "Comment header mentions GRCh38, though landmark SNP coordinates match GRCh37; "
                "verify the file's genome build before interpreting ClinVar coordinates."
            )
    else:
        detected_build = "Unknown (assumed GRCh37)"

    elapsed = time.perf_counter() - t_start
    stats = ScanStats(
        total_rows=total_rows,
        called_rows=called_rows,
        no_call_rows=no_call_rows,
        indel_rows=indel_rows,
        malformed_rows=malformed_rows,
        parse_seconds=round(elapsed, 4),
        build_warning=build_warning,
        detected_format=detected_format,
        detected_build=detected_build,
        discordant_duplicates=len(discordant_rsids),
    )
    return ScanResult(
        stats=stats,
        matched_calls=matched_calls,
        discordant_rsids=discordant_rsids,
    )


@contextlib.contextmanager
def open_dna_binary_stream(
    raw_stream: BinaryIO,
    filename: str = "",
    max_uncompressed_bytes: int = MAX_UNCOMPRESSED_BYTES,
) -> Iterator[Tuple[Iterable[str], str]]:
    """Open plain text, `.gz`/`.vcf.gz`, or `.zip` DNA archives safely with decompression bounds."""
    head = raw_stream.read(4)
    is_zip = head[:4] == b"PK\x03\x04"
    is_gz = head[:2] == b"\x1f\x8b"

    if raw_stream.seekable():
        raw_stream.seek(0)
        reconstructed: BinaryIO = raw_stream
    else:
        # Wrap non-seekable streams with buffered prefix
        rest = raw_stream.read(max_uncompressed_bytes + 1)
        reconstructed = io.BytesIO(head + rest)

    if is_zip:
        with zipfile.ZipFile(reconstructed, "r") as zf:
            candidates = []
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name_low = info.filename.lower()
                base_name = Path(info.filename).name
                if name_low.startswith("__macosx/") or base_name.startswith("._"):
                    continue
                if any(name_low.endswith(ext) for ext in _ARCHIVE_ALLOWED_EXTS):
                    candidates.append(info)

            if not candidates:
                raise ValueError(
                    "ZIP archive does not contain a supported DNA file (.csv, .txt, .tsv, .vcf, .gz)."
                )
            chosen = max(candidates, key=lambda item: item.file_size)
            inner_name = Path(chosen.filename).name
            with zf.open(chosen, "r") as member_raw:
                bounded_member = _BoundedBinaryReader(member_raw, max_uncompressed_bytes)
                if inner_name.lower().endswith(".gz"):
                    with gzip.GzipFile(fileobj=bounded_member, mode="rb") as gz:
                        bounded_gz = _BoundedBinaryReader(gz, max_uncompressed_bytes)
                        text_wrap = io.TextIOWrapper(
                            bounded_gz, encoding="utf-8", errors="replace"
                        )
                        yield text_wrap, inner_name
                else:
                    text_wrap = io.TextIOWrapper(
                        bounded_member, encoding="utf-8", errors="replace"
                    )
                    yield text_wrap, inner_name
        return

    if is_gz:
        with gzip.GzipFile(fileobj=reconstructed, mode="rb") as gz:
            bounded_gz = _BoundedBinaryReader(gz, max_uncompressed_bytes)
            text_wrap = io.TextIOWrapper(bounded_gz, encoding="utf-8", errors="replace")
            yield text_wrap, Path(filename).name or "uploaded_dna.gz"
        return

    text_wrap = io.TextIOWrapper(
        reconstructed, encoding="utf-8", errors="replace", line_buffering=False
    )
    yield text_wrap, Path(filename).name or "uploaded_dna.txt"


def scan_dna_bytes(
    raw_bytes: bytes,
    filename: str = "",
    target_rsids: Optional[AbstractSet[str]] = None,
    target_positions: Optional[Dict[Tuple[str, int], str]] = None,
    max_uncompressed_bytes: int = MAX_UNCOMPRESSED_BYTES,
) -> ScanResult:
    """Scan in-memory plain, `.gz`, or `.zip` DNA file bytes."""
    bio = io.BytesIO(raw_bytes)
    with open_dna_binary_stream(
        bio, filename=filename, max_uncompressed_bytes=max_uncompressed_bytes
    ) as (lines, _inner):
        return scan_dna_stream(
            lines, target_rsids=target_rsids, target_positions=target_positions
        )


def scan_dna_file(
    path: Path,
    target_rsids: Optional[AbstractSet[str]] = None,
    target_positions: Optional[Dict[Tuple[str, int], str]] = None,
) -> ScanResult:
    """Open and stream-parse a local DNA file (`.csv`, `.txt`, `.tsv`, `.vcf`, `.gz`, `.zip`)."""
    with open(path, "rb", buffering=1024 * 1024) as raw_handle:
        head = raw_handle.read(4)
        raw_handle.seek(0)
        if head[:4] == b"PK\x03\x04" or head[:2] == b"\x1f\x8b":
            with open_dna_binary_stream(raw_handle, filename=path.name) as (lines, _inner):
                return scan_dna_stream(
                    lines, target_rsids=target_rsids, target_positions=target_positions
                )
        text_handle = io.TextIOWrapper(raw_handle, encoding="utf-8", errors="replace")
        return scan_dna_stream(
            text_handle, target_rsids=target_rsids, target_positions=target_positions
        )
