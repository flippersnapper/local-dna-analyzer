from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

from analyzer.clinvar import CLINVAR_URL, build_clinvar_db
from analyzer.engine import DEFAULT_SNPS_PATH, analyze_file
from analyzer.gui import launch_gui
from analyzer.paths import detect_cloud_sync_provider, get_default_clinvar_db
from analyzer.report import render_html_report
from analyzer.server import create_server


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dna_analyzer",
        description=(
            "100% local, privacy-first analyzer for consumer raw DNA files "
            "(MyHeritage, 23andMe, AncestryDNA, FTDNA, LivingDNA, VCF, .zip, .gz). "
            "Launches the native desktop GUI by default with zero network ports."
        ),
    )
    parser.add_argument(
        "input_file",
        nargs="?",
        help="Path to raw DNA file (.csv, .txt, .tsv, .vcf, .zip, .gz) to generate a standalone HTML report.",
    )
    parser.add_argument(
        "-o",
        "--output",
        help="Output HTML report path (default: <input_stem>_report.html).",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        help="Launch the native desktop GUI (default when no input file is given).",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Launch the optional 127.0.0.1 browser web UI instead of the native desktop GUI.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Port for the optional --serve 127.0.0.1 web UI (default: 8765).",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not automatically open the browser when starting --serve.",
    )
    parser.add_argument(
        "--update-db",
        action="store_true",
        help="Download/update NCBI ClinVar (GRCh37 + GRCh38) into local AppData SQLite index.",
    )
    parser.add_argument(
        "--clinvar-source",
        default=CLINVAR_URL,
        help="Override ClinVar variant_summary.txt.gz URL or local file path.",
    )
    parser.add_argument(
        "--clinvar-db",
        default=None,
        help="Override path to local ClinVar SQLite index (default: per-user AppData).",
    )
    parser.add_argument(
        "--snps",
        default=str(DEFAULT_SNPS_PATH),
        help="Path to curated SNPs JSON file (default: bundled data/snps.json).",
    )
    return parser


def _run_update_db(db_path: Path, source: str) -> None:
    print(f"[ClinVar] Streaming GRCh37 + GRCh38 variants from: {source}")
    last_printed = {"rows": 0}

    def _progress(info: Dict[str, Any]) -> None:
        scanned = int(info.get("scanned_rows", 0))
        stored = int(info.get("stored_rows", 0))
        stage = str(info.get("stage", ""))
        if stage in ("connecting", "finalizing", "complete") or scanned - last_printed["rows"] >= 250000:
            last_printed["rows"] = scanned
            print(f"[ClinVar] stage={stage} scanned={scanned:,} indexed={stored:,}")

    status = build_clinvar_db(db_path=db_path, source=source, progress_cb=_progress)
    print(
        f"[ClinVar] Ready: {status['grch37_variants']:,} GRCh37 + "
        f"{status.get('grch38_variants', 0):,} GRCh38 variants saved to "
        f"{status['db_path']} ({status['file_size_mb']} MB)"
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    snps_path = Path(args.snps)
    custom_db = Path(args.clinvar_db) if args.clinvar_db else None

    if args.update_db:
        write_db_path = custom_db or get_default_clinvar_db(for_write=True)
        _run_update_db(write_db_path, args.clinvar_source)
        if not args.input_file and not args.serve and not args.gui:
            return 0

    read_db_path = custom_db or get_default_clinvar_db(for_write=False)

    if args.input_file and not args.serve and not args.gui:
        input_path = Path(args.input_file)
        if not input_path.exists():
            print(f"Error: Input file not found: {input_path}", file=sys.stderr)
            return 1

        out_path = (
            Path(args.output)
            if args.output
            else input_path.with_name(f"{input_path.stem}_report.html")
        )
        report = analyze_file(
            input_path,
            snps_path=snps_path,
            clinvar_db_path=read_db_path,
        )
        html = render_html_report(report, web_mode=False)
        out_path.write_text(html, encoding="utf-8")

        st = report["stats"]
        print(f"Analyzed: {input_path}")
        print(
            f"Format: {st.get('detected_format', 'CSV')} | "
            f"Build: {st.get('detected_build', 'GRCh37')}"
        )
        print(
            f"Rows: total={st['total_rows']:,} called={st['called_rows']:,} "
            f"no_call={st['no_call_rows']:,} indels={st['indel_rows']:,} "
            f"malformed={st['malformed_rows']:,} time={st['parse_seconds']:.3f}s"
        )
        print(
            f"Matches: curated={st['curated_matched']}/{st['curated_total']} "
            f"clinvar={st['clinvar_matched']} notable={st['notable_count']}"
        )
        if st.get("build_warning"):
            print(f"WARNING: {st['build_warning']}")
        cloud = detect_cloud_sync_provider(out_path)
        if cloud:
            print(
                f"PRIVACY WARNING: Output path is inside a {cloud}-synced folder ({out_path}). "
                f"Move the HTML report to a purely local folder if you do not want it synced."
            )
        print(f"Report written to: {out_path}")
        return 0

    if args.serve:
        write_db_path = custom_db or get_default_clinvar_db(for_write=True)
        server_db = write_db_path if write_db_path.exists() else read_db_path
        server = create_server(
            port=args.port,
            snps_path=snps_path,
            clinvar_db_path=server_db,
            clinvar_source=args.clinvar_source,
        )
        actual_port = server.server_address[1]
        url = f"http://127.0.0.1:{actual_port}/"
        print(f"Local DNA Analyzer serving at {url} (100% local, zero uploads)")
        print("Press Ctrl+C to stop.")
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down local server.")
        finally:
            server.server_close()
        return 0

    return launch_gui(
        snps_path=snps_path,
        clinvar_db_path=custom_db,
        clinvar_source=args.clinvar_source,
    )


if __name__ == "__main__":
    raise SystemExit(main())
