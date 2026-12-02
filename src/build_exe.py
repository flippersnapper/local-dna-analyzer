from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build standalone LocalDNAAnalyzer.exe via PyInstaller.")
    parser.add_argument(
        "--console",
        action="store_true",
        help="Build with a console window attached (default: windowed GUI executable).",
    )
    args = parser.parse_args()

    src_root = Path(__file__).resolve().parent
    project_root = src_root.parent
    sep = os.pathsep
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--console" if args.console else "--windowed",
        "--name",
        "LocalDNAAnalyzer",
        "--distpath",
        str(project_root),
        "--workpath",
        str(src_root / "build"),
        "--specpath",
        str(src_root / "build"),
        "--paths",
        str(src_root),
        "--add-data",
        f"{src_root / 'data' / 'snps.json'}{sep}data",
        "--add-data",
        f"{src_root / 'tests' / 'sample_myheritage.csv'}{sep}tests",
        str(src_root / "dna_analyzer.py"),
    ]
    print("Running:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(src_root), check=False)
    if res.returncode == 0:
        ext = ".exe" if sys.platform == "win32" else ""
        print(f"Built executable: {project_root / ('LocalDNAAnalyzer' + ext)}")
    return res.returncode


if __name__ == "__main__":
    raise SystemExit(main())
