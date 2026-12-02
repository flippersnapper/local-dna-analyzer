from __future__ import annotations

import contextlib
import gzip
import io
import os
import sqlite3
import threading
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Set, Tuple

from analyzer.parser import CalledVariant, normalize_chromosome
from analyzer.paths import get_default_clinvar_db

CLINVAR_URL = "https://ftp.ncbi.nlm.nih.gov/pub/clinvar/tab_delimited/variant_summary.txt.gz"
DEFAULT_CLINVAR_DB = get_default_clinvar_db(for_write=False)

_SUPPORTED_ASSEMBLIES = frozenset(("GRCh37", "GRCh38"))
_VALID_DNA_CHARS = frozenset(("A", "C", "G", "T"))
_EXCLUDED_TYPES = frozenset(("Haplotype", "Phase unknown"))
_BENIGN_OR_UNCERTAIN_PREFIXES = (
    "benign",
    "likely benign",
    "uncertain",
    "not provided",
    "no interpretation",
    "no classification",
)
_ASSOCIATION_KEYWORDS = (
    "risk factor",
    "association",
    "protective",
    "affects",
    "confers sensitivity",
)

_RSID_CACHE_LOCK = threading.Lock()
_RSID_CACHE: Optional[Tuple[str, int, FrozenSet[str]]] = None
_POS_CACHE_LOCK = threading.Lock()
_POS_CACHE: Dict[Tuple[str, int, str], Dict[Tuple[str, int], str]] = {}


def review_status_to_stars(review_status: str) -> int:
    """Convert NCBI ClinVar ReviewStatus text to 0-4 gold stars."""
    low = review_status.strip().lower()
    if "practice guideline" in low:
        return 4
    if "reviewed by expert panel" in low:
        return 3
    if "criteria provided, multiple submitters, no conflicts" in low:
        return 2
    if "criteria provided, single submitter" in low:
        return 1
    return 0


def classify_clinvar_row(
    clinsig: str,
    review_status: str,
    var_type: str,
) -> Optional[Tuple[str, str, int, int]]:
    """Classify a ClinVar row into (badge, category, stars, priority).

    Returns None when the variant is benign, uncertain, conflicting, or non-actionable.
    """
    if var_type.strip() in _EXCLUDED_TYPES:
        return None

    stars = review_status_to_stars(review_status)
    clinsig_low = clinsig.strip().lower()
    if not clinsig_low or "conflicting" in clinsig_low:
        return None
    for prefix in _BENIGN_OR_UNCERTAIN_PREFIXES:
        if clinsig_low.startswith(prefix):
            return None

    if "pathogenic" in clinsig_low:
        category = (
            "Pharmacogenomics"
            if "drug response" in clinsig_low
            else "ClinVar Clinical Findings"
        )
        return ("ClinVar Pathogenic", category, stars, 3)

    if "drug response" in clinsig_low:
        badge = "Well-Established" if stars >= 2 else "Research Association"
        return (badge, "Pharmacogenomics", stars, 2)

    for kw in _ASSOCIATION_KEYWORDS:
        if kw in clinsig_low:
            badge = "Well-Established" if stars >= 3 else "Research Association"
            return (badge, "ClinVar Clinical Findings", stars, 1)

    return None


def _clean_phenotypes(raw_pheno: str) -> str:
    if not raw_pheno:
        return "Not specified"
    seen: List[str] = []
    seen_low: Set[str] = set()
    for part in raw_pheno.replace("|", ";").split(";"):
        item = part.strip()
        if not item:
            continue
        low = item.lower()
        if low in ("not provided", "not specified", "-"):
            continue
        if low not in seen_low:
            seen_low.add(low)
            seen.append(item)
    return "; ".join(seen) if seen else "Not specified"


def _is_valid_allele(allele: str) -> bool:
    if not allele:
        return False
    low = allele.lower()
    if low in ("na", "-"):
        return False
    return set(allele) <= _VALID_DNA_CHARS


def _open_clinvar_text_stream(source: str) -> contextlib.AbstractContextManager[io.TextIOWrapper]:
    """Open an HTTP/HTTPS URL or local `.gz`/plain TSV stream safely."""

    @contextlib.contextmanager
    def _stream() -> Iterable[io.TextIOWrapper]:
        is_url = source.startswith("http://") or source.startswith("https://")
        if is_url:
            req = urllib.request.Request(
                source,
                headers={"User-Agent": "LocalDNAAnalyzer/1.0 (+127.0.0.1)"},
            )
            raw_cm = urllib.request.urlopen(req, timeout=60)
        else:
            raw_cm = open(source, "rb")

        with raw_cm as raw_stream:
            magic = raw_stream.read(2) if not is_url else b""
            if not is_url:
                raw_stream.seek(0)
                is_gzip = magic == b"\x1f\x8b" or source.lower().endswith(".gz")
            else:
                is_gzip = source.lower().endswith(".gz")

            if is_gzip:
                gz = gzip.GzipFile(fileobj=raw_stream, mode="rb")
                with gz:
                    text_stream = io.TextIOWrapper(
                        gz, encoding="utf-8", errors="replace", newline=""
                    )
                    yield text_stream
            else:
                text_stream = io.TextIOWrapper(
                    raw_stream, encoding="utf-8", errors="replace", newline=""
                )
                yield text_stream

    return _stream()


def _resolve_col(col_map: Dict[str, int], *candidates: str) -> Optional[int]:
    for name in candidates:
        if name in col_map:
            return col_map[name]
    return None


def _has_assembly_column(conn: sqlite3.Connection) -> bool:
    cols = {row[1] for row in conn.execute("PRAGMA table_info(clinvar_variants)")}
    return "assembly" in cols


def build_clinvar_db(
    db_path: Optional[Path] = None,
    source: str = CLINVAR_URL,
    progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Stream NCBI ClinVar variant_summary.txt.gz into a dual-assembly (GRCh37 + GRCh38) SQLite index."""
    db_path = Path(db_path) if db_path is not None else get_default_clinvar_db(for_write=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = db_path.with_suffix(".db.tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    scanned_rows = 0
    stored_rows = 0
    grch37_rows = 0
    grch38_rows = 0
    batch: List[Tuple[Any, ...]] = []

    def _notify(stage: str) -> None:
        if progress_cb is not None:
            progress_cb(
                {
                    "stage": stage,
                    "scanned_rows": scanned_rows,
                    "stored_rows": stored_rows,
                }
            )

    _notify("connecting")

    try:
        with contextlib.closing(sqlite3.connect(str(tmp_path))) as conn:
            conn.execute("PRAGMA journal_mode = OFF")
            conn.execute("PRAGMA synchronous = OFF")
            conn.execute("PRAGMA temp_store = MEMORY")
            conn.execute(
                """
                CREATE TABLE clinvar_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE clinvar_variants (
                    assembly TEXT NOT NULL,
                    rsid TEXT NOT NULL,
                    chromosome TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    ref_allele TEXT NOT NULL,
                    alt_allele TEXT NOT NULL,
                    gene TEXT NOT NULL,
                    clinical_significance TEXT NOT NULL,
                    review_status TEXT NOT NULL,
                    review_stars INTEGER NOT NULL,
                    traits TEXT NOT NULL,
                    variation_id INTEGER NOT NULL,
                    badge TEXT NOT NULL,
                    category TEXT NOT NULL,
                    PRIMARY KEY (assembly, rsid, ref_allele, alt_allele)
                )
                """
            )

            with _open_clinvar_text_stream(source) as text_stream:
                header_line = text_stream.readline()
                if not header_line:
                    raise ValueError("ClinVar source file is empty.")
                header_cols = [col.strip() for col in header_line.rstrip("\r\n").split("\t")]
                col_map = {name: idx for idx, name in enumerate(header_cols)}

                idx_assembly = _resolve_col(col_map, "Assembly")
                idx_type = _resolve_col(col_map, "Type")
                idx_gene = _resolve_col(col_map, "GeneSymbol")
                idx_clinsig = _resolve_col(col_map, "ClinicalSignificance")
                idx_rs = _resolve_col(col_map, "RS# (dbSNP)")
                idx_pheno = _resolve_col(col_map, "PhenotypeList")
                idx_chrom = _resolve_col(col_map, "Chromosome")
                idx_review = _resolve_col(col_map, "ReviewStatus")
                idx_varid = _resolve_col(col_map, "VariationID")
                idx_pos_vcf = _resolve_col(col_map, "PositionVCF")
                idx_start = _resolve_col(col_map, "Start")
                idx_ref_vcf = _resolve_col(col_map, "ReferenceAlleleVCF")
                idx_ref_alt = _resolve_col(col_map, "ReferenceAllele")
                idx_alt_vcf = _resolve_col(col_map, "AlternateAlleleVCF")
                idx_alt_alt = _resolve_col(col_map, "AlternateAllele")

                required = (
                    idx_assembly,
                    idx_type,
                    idx_gene,
                    idx_clinsig,
                    idx_rs,
                    idx_pheno,
                    idx_chrom,
                    idx_review,
                    idx_varid,
                )
                if any(col is None for col in required):
                    raise ValueError(
                        "Unexpected ClinVar header format; missing required columns."
                    )

                _notify("indexing")

                insert_sql = """
                    INSERT OR REPLACE INTO clinvar_variants (
                        assembly, rsid, chromosome, position, ref_allele, alt_allele,
                        gene, clinical_significance, review_status, review_stars,
                        traits, variation_id, badge, category
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """

                for line in text_stream:
                    scanned_rows += 1
                    fields = line.rstrip("\r\n").split("\t")
                    if len(fields) < len(header_cols):
                        continue

                    assembly = fields[idx_assembly].strip()  # type: ignore[index]
                    if assembly not in _SUPPORTED_ASSEMBLIES:
                        continue

                    rs_raw = fields[idx_rs].strip()  # type: ignore[index]
                    if not rs_raw or rs_raw == "-1" or not rs_raw.isdigit():
                        continue

                    clinsig = fields[idx_clinsig].strip()  # type: ignore[index]
                    review_status = fields[idx_review].strip()  # type: ignore[index]
                    var_type = fields[idx_type].strip()  # type: ignore[index]
                    classified = classify_clinvar_row(clinsig, review_status, var_type)
                    if classified is None:
                        continue

                    ref = ""
                    if idx_ref_vcf is not None:
                        ref = fields[idx_ref_vcf].strip().upper()
                    if not _is_valid_allele(ref) and idx_ref_alt is not None:
                        ref = fields[idx_ref_alt].strip().upper()

                    alt = ""
                    if idx_alt_vcf is not None:
                        alt = fields[idx_alt_vcf].strip().upper()
                    if not _is_valid_allele(alt) and idx_alt_alt is not None:
                        alt = fields[idx_alt_alt].strip().upper()

                    if not (_is_valid_allele(ref) and _is_valid_allele(alt)) or ref == alt:
                        continue

                    pos_str = ""
                    if idx_pos_vcf is not None:
                        pos_str = fields[idx_pos_vcf].strip()
                    if (not pos_str or not pos_str.isdigit()) and idx_start is not None:
                        pos_str = fields[idx_start].strip()
                    if not pos_str.isdigit():
                        continue

                    varid_str = fields[idx_varid].strip()  # type: ignore[index]
                    if not varid_str.isdigit():
                        continue

                    badge, category, stars, _priority = classified
                    rsid = f"rs{rs_raw}"
                    chrom = normalize_chromosome(fields[idx_chrom])  # type: ignore[index]
                    gene = fields[idx_gene].strip() or "Intergenic"  # type: ignore[index]
                    traits = _clean_phenotypes(fields[idx_pheno])  # type: ignore[index]

                    batch.append(
                        (
                            assembly,
                            rsid,
                            chrom,
                            int(pos_str),
                            ref,
                            alt,
                            gene,
                            clinsig,
                            review_status,
                            stars,
                            traits,
                            int(varid_str),
                            badge,
                            category,
                        )
                    )
                    stored_rows += 1
                    if assembly == "GRCh37":
                        grch37_rows += 1
                    else:
                        grch38_rows += 1

                    if len(batch) >= 5000:
                        conn.executemany(insert_sql, batch)
                        batch.clear()
                        _notify("indexing")

                if batch:
                    conn.executemany(insert_sql, batch)
                    batch.clear()

            _notify("finalizing")
            conn.execute("CREATE INDEX idx_clinvar_asm_rsid ON clinvar_variants(assembly, rsid)")
            conn.execute("CREATE INDEX idx_clinvar_asm_pos ON clinvar_variants(assembly, chromosome, position)")
            updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            meta_rows = [
                ("schema_version", "2"),
                ("updated_at", updated_at),
                ("source", source),
                ("grch37_variants", str(grch37_rows)),
                ("grch38_variants", str(grch38_rows)),
                ("total_variants", str(stored_rows)),
                ("scanned_rows", str(scanned_rows)),
            ]
            conn.executemany(
                "INSERT OR REPLACE INTO clinvar_meta (key, value) VALUES (?, ?)",
                meta_rows,
            )
            conn.commit()
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise

    os.replace(str(tmp_path), str(db_path))
    with _RSID_CACHE_LOCK:
        global _RSID_CACHE
        _RSID_CACHE = None
    with _POS_CACHE_LOCK:
        _POS_CACHE.clear()

    _notify("complete")
    return get_clinvar_status(db_path)


def get_clinvar_status(db_path: Optional[Path] = None) -> Dict[str, Any]:
    """Return installation status and metadata for the local ClinVar SQLite DB."""
    db_path = Path(db_path) if db_path is not None else get_default_clinvar_db(for_write=False)
    if not db_path.exists():
        return {
            "installed": False,
            "db_path": str(db_path),
            "schema_version": 0,
            "assemblies": [],
            "updated_at": None,
            "source": None,
            "grch37_variants": 0,
            "grch38_variants": 0,
            "scanned_rows": 0,
            "file_size_mb": 0.0,
        }

    meta: Dict[str, str] = {}
    has_asm = False
    with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
        for key, value in conn.execute("SELECT key, value FROM clinvar_meta"):
            meta[str(key)] = str(value)
        has_asm = _has_assembly_column(conn)

    schema_version = int(meta.get("schema_version", "2" if has_asm else "1"))
    grch37_cnt = int(meta.get("grch37_variants", "0"))
    grch38_cnt = int(meta.get("grch38_variants", "0"))
    assemblies = ["GRCh37", "GRCh38"] if schema_version >= 2 and has_asm else ["GRCh37"]

    size_mb = round(db_path.stat().st_size / (1024 * 1024), 2)
    return {
        "installed": True,
        "db_path": str(db_path),
        "schema_version": schema_version,
        "assemblies": assemblies,
        "updated_at": meta.get("updated_at"),
        "source": meta.get("source"),
        "grch37_variants": grch37_cnt,
        "grch38_variants": grch38_cnt,
        "scanned_rows": int(meta.get("scanned_rows", "0")),
        "file_size_mb": size_mb,
    }


def get_clinvar_rsids(db_path: Optional[Path] = None) -> FrozenSet[str]:
    """Load and cache all indexed ClinVar RSIDs for fast stream filtering."""
    global _RSID_CACHE
    db_path = Path(db_path) if db_path is not None else get_default_clinvar_db(for_write=False)
    if not db_path.exists():
        return frozenset()

    path_key = str(db_path.resolve())
    mtime_ns = db_path.stat().st_mtime_ns
    with _RSID_CACHE_LOCK:
        if (
            _RSID_CACHE is not None
            and _RSID_CACHE[0] == path_key
            and _RSID_CACHE[1] == mtime_ns
        ):
            return _RSID_CACHE[2]

    with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
        rows = conn.execute("SELECT DISTINCT rsid FROM clinvar_variants").fetchall()
        rsids = frozenset(row[0] for row in rows)

    with _RSID_CACHE_LOCK:
        _RSID_CACHE = (path_key, mtime_ns, rsids)
    return rsids


def get_clinvar_positions(
    db_path: Optional[Path] = None,
    assembly: str = "GRCh37",
) -> Dict[Tuple[str, int], str]:
    """Load and cache `(chromosome, position) -> rsid` for VCF `ID == '.'` matching."""
    db_path = Path(db_path) if db_path is not None else get_default_clinvar_db(for_write=False)
    if not db_path.exists():
        return {}

    path_key = str(db_path.resolve())
    mtime_ns = db_path.stat().st_mtime_ns
    cache_key = (path_key, mtime_ns, assembly)
    with _POS_CACHE_LOCK:
        cached = _POS_CACHE.get(cache_key)
        if cached is not None:
            return cached

    mapping: Dict[Tuple[str, int], str] = {}
    with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
        has_asm = _has_assembly_column(conn)
        if has_asm:
            cursor = conn.execute(
                "SELECT chromosome, position, rsid FROM clinvar_variants WHERE assembly = ?",
                (assembly,),
            )
        elif assembly == "GRCh37":
            cursor = conn.execute("SELECT chromosome, position, rsid FROM clinvar_variants")
        else:
            cursor = ()
        for chrom, pos, rsid in cursor:
            mapping[(str(chrom), int(pos))] = str(rsid)

    with _POS_CACHE_LOCK:
        _POS_CACHE.clear()
        _POS_CACHE[cache_key] = mapping
    return mapping


def user_carries_clinvar_alt(
    norm_gt: str,
    ref: str,
    alt: str,
) -> Optional[Tuple[str, int]]:
    """Determine if a user's normalized GRCh37 `+` strand genotype carries the ClinVar ALT allele.

    Never flags homozygous reference (`REF/REF`) or mismatched indel types.
    Returns `(zygosity_label, alt_copy_count)` or None.
    """
    if len(ref) == 1 and len(alt) == 1:
        if "I" in norm_gt or "D" in norm_gt:
            return None
        copies = norm_gt.count(alt)
        if copies == 0:
            return None
        if len(norm_gt) == 1:
            return ("Hemizygous / Single-Copy Variant", 1)
        if copies == 2:
            return ("Homozygous Variant", 2)
        return ("Heterozygous Carrier", 1)

    if len(ref) > len(alt):
        # Deletion: Illumina/MyHeritage 'D' represents the shorter deleted allele.
        copies = norm_gt.count("D")
        if copies == 0:
            return None
        if len(norm_gt) == 1:
            return ("Hemizygous Deletion", 1)
        if copies == 2:
            return ("Homozygous Deletion", 2)
        return ("Heterozygous Deletion Carrier", 1)

    if len(alt) > len(ref):
        # Insertion: Illumina/MyHeritage 'I' represents the longer inserted allele.
        copies = norm_gt.count("I")
        if copies == 0:
            return None
        if len(norm_gt) == 1:
            return ("Hemizygous Insertion", 1)
        if copies == 2:
            return ("Homozygous Insertion", 2)
        return ("Heterozygous Insertion Carrier", 1)

    return None


def lookup_clinvar_by_rsids(
    db_path: Path,
    rsids: Iterable[str],
    assembly: str = "GRCh37",
) -> Dict[str, List[Dict[str, Any]]]:
    """Fetch ClinVar annotations keyed by RSID in safe SQLite chunks."""
    db_path = Path(db_path)
    rsid_list = sorted(set(rsids))
    if not db_path.exists() or not rsid_list:
        return {}

    results: Dict[str, List[Dict[str, Any]]] = {}
    with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
        conn.row_factory = sqlite3.Row
        has_asm = _has_assembly_column(conn)
        if not has_asm and assembly != "GRCh37":
            return {}
        for start in range(0, len(rsid_list), 500):
            chunk = rsid_list[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            if has_asm:
                query = (
                    "SELECT rsid, chromosome, position, ref_allele, alt_allele, gene, "
                    "clinical_significance, review_status, review_stars, traits, "
                    "variation_id, badge, category "
                    f"FROM clinvar_variants WHERE assembly = ? AND rsid IN ({placeholders})"
                )
                params: Tuple[Any, ...] = (assembly, *chunk)
            else:
                query = (
                    "SELECT rsid, chromosome, position, ref_allele, alt_allele, gene, "
                    "clinical_significance, review_status, review_stars, traits, "
                    "variation_id, badge, category "
                    f"FROM clinvar_variants WHERE rsid IN ({placeholders})"
                )
                params = tuple(chunk)
            for row in conn.execute(query, params):
                entry = dict(row)
                results.setdefault(entry["rsid"], []).append(entry)
    return results


def lookup_clinvar_by_positions(
    db_path: Path,
    positions: Iterable[Tuple[str, int]],
    assembly: str = "GRCh37",
) -> Dict[Tuple[str, int], List[Dict[str, Any]]]:
    """Fetch ClinVar annotations keyed by `(chromosome, position)` for coordinate lookups."""
    db_path = Path(db_path)
    pos_list = sorted(set((str(c), int(p)) for c, p in positions))
    if not db_path.exists() or not pos_list:
        return {}

    results: Dict[Tuple[str, int], List[Dict[str, Any]]] = {}
    with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
        conn.row_factory = sqlite3.Row
        has_asm = _has_assembly_column(conn)
        if not has_asm and assembly != "GRCh37":
            return {}
        for start in range(0, len(pos_list), 250):
            chunk = pos_list[start : start + 250]
            clauses = " OR ".join("(chromosome = ? AND position = ?)" for _ in chunk)
            flat_params: List[Any] = []
            for chrom, pos in chunk:
                flat_params.extend((chrom, pos))
            if has_asm:
                query = (
                    "SELECT rsid, chromosome, position, ref_allele, alt_allele, gene, "
                    "clinical_significance, review_status, review_stars, traits, "
                    "variation_id, badge, category "
                    f"FROM clinvar_variants WHERE assembly = ? AND ({clauses})"
                )
                params = [assembly] + flat_params
            else:
                query = (
                    "SELECT rsid, chromosome, position, ref_allele, alt_allele, gene, "
                    "clinical_significance, review_status, review_stars, traits, "
                    "variation_id, badge, category "
                    f"FROM clinvar_variants WHERE ({clauses})"
                )
                params = flat_params
            for row in conn.execute(query, params):
                entry = dict(row)
                results.setdefault((str(entry["chromosome"]), int(entry["position"])), []).append(entry)
    return results


def _clinvar_everyday_text(entry: Dict[str, Any], copies: int, zygosity: str) -> str:
    """Create a plain-English explanation for non-professionals from a ClinVar hit."""
    traits = entry["traits"]
    if entry["category"] == "Pharmacogenomics":
        return (
            f"This gene marker can change how your body processes or reacts to medications linked "
            f"to {traits}. Share it with a doctor or pharmacist for real lab confirmation before "
            f"adjusting any prescription."
        )
    if entry["badge"] == "ClinVar Pathogenic":
        if copies == 1 and "Heterozygous" in zygosity:
            return (
                f"Your raw file shows 1 copy of a variant linked in medical databases to {traits}. "
                f"For many recessive conditions, having 1 copy just means being an unaffected carrier, "
                f"and consumer DNA chips sometimes misread rare medical spots—ask a doctor for a "
                f"clinical lab test to verify rather than worrying."
            )
        return (
            f"Your raw DNA file reported a {zygosity.lower()} match for a variant linked to {traits}. "
            f"Because home DNA chips have a higher false-positive rate on rare medical variants, "
            f"ask a doctor for a certified clinical genetic test before drawing conclusions."
        )
    return (
        f"Research reports link this variant to {traits}, which acts as a gentle statistical nudge "
        f"rather than a guarantee—everyday lifestyle and doctor checkups matter far more."
    )


def match_clinvar_variants(
    db_path: Path,
    matched_calls: Dict[str, CalledVariant],
    exclude_rsids: Optional[Set[str]] = None,
    discordant_rsids: Optional[Set[str]] = None,
    assembly: str = "GRCh37",
) -> List[Dict[str, Any]]:
    """Cross-reference called SNPs against the local ClinVar SQLite index for `assembly`."""
    db_path = Path(db_path)
    if not db_path.exists() or not matched_calls:
        return []

    excluded = exclude_rsids or set()
    candidate_rsids = [rs for rs in matched_calls if rs not in excluded]
    if not candidate_rsids:
        return []

    grouped = lookup_clinvar_by_rsids(db_path, candidate_rsids, assembly=assembly)
    findings: List[Dict[str, Any]] = []

    for rsid, entries in grouped.items():
        call = matched_calls.get(rsid)
        if call is None:
            continue

        # Sort highest review stars first, then pathogenic badge priority.
        entries_sorted = sorted(
            entries,
            key=lambda e: (
                1 if e["badge"] == "ClinVar Pathogenic" else 0,
                int(e["review_stars"]),
            ),
            reverse=True,
        )

        for entry in entries_sorted:
            if (
                call.chromosome
                and entry["chromosome"]
                and call.chromosome != entry["chromosome"]
            ):
                continue
            carry = user_carries_clinvar_alt(
                call.normalized_result,
                entry["ref_allele"],
                entry["alt_allele"],
            )
            if carry is None:
                continue

            zygosity, copies = carry
            rs_num = rsid[2:] if rsid.startswith("rs") else rsid
            variation_id = int(entry["variation_id"])
            stars = int(entry["review_stars"])
            impact = (
                "notable"
                if entry["badge"] == "ClinVar Pathogenic" or copies == 2
                else "moderate"
            )

            is_discordant = bool(discordant_rsids and rsid in discordant_rsids)
            everyday = _clinvar_everyday_text(entry, copies, zygosity)
            interp = (
                f"ClinVar classifies {entry['ref_allele']}>{entry['alt_allele']} as "
                f"{entry['clinical_significance']} ({stars}/4 review stars: "
                f"{entry['review_status']}). Reported condition/trait: {entry['traits']}. "
                f"Your genotype carries {copies} copy/copies of the annotated allele."
            )
            if is_discordant:
                warn_prefix = (
                    "[Duplicate Probe Warning: your DNA chip had conflicting reads for this marker] "
                )
                everyday = warn_prefix + everyday
                interp = warn_prefix + interp

            findings.append(
                {
                    "rsid": rsid,
                    "chromosome": call.chromosome or entry["chromosome"],
                    "position": call.position or int(entry["position"]),
                    "gene": entry["gene"],
                    "category": entry["category"],
                    "trait": entry["traits"],
                    "evidence_level": entry["badge"],
                    "impact": impact,
                    "raw_result": call.raw_result,
                    "normalized_result": call.normalized_result,
                    "genotype_label": f"{zygosity} ({entry['clinical_significance']})",
                    "everyday_takeaway": everyday,
                    "interpretation": interp,
                    "study_basis": f"NCBI ClinVar ({stars}/4 review stars: {entry['review_status']})",
                    "discordant_probe": is_discordant,
                    "source": "ClinVar",
                    "clinvar_significance": entry["clinical_significance"],
                    "clinvar_review_status": entry["review_status"],
                    "clinvar_stars": stars,
                    "clinvar_variation_id": variation_id,
                    "ref_allele": entry["ref_allele"],
                    "alt_allele": entry["alt_allele"],
                    "snpedia_url": f"https://www.snpedia.com/index.php/Rs{rs_num}",
                    "dbsnp_url": f"https://www.ncbi.nlm.nih.gov/snp/{rsid}",
                    "clinvar_url": f"https://www.ncbi.nlm.nih.gov/clinvar/variation/{variation_id}/",
                    "pubmed_url": f"https://pubmed.ncbi.nlm.nih.gov/?term={rsid}",
                    "gwas_url": f"https://www.ebi.ac.uk/gwas/variants/{rsid}",
                }
            )
            break

    findings.sort(
        key=lambda item: (
            0 if item["evidence_level"] == "ClinVar Pathogenic" else 1,
            -int(item.get("clinvar_stars", 0)),
            item["gene"],
            item["rsid"],
        )
    )
    return findings
