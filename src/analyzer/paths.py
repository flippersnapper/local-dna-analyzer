from __future__ import annotations

import atexit
import os
import sys
import tempfile
from pathlib import Path
from typing import List, Optional

_CLOUD_PART_MATCHES = (
    ("onedrive", "OneDrive"),
    ("dropbox", "Dropbox"),
    ("google drive", "Google Drive"),
    ("googledrive", "Google Drive"),
    ("my drive", "Google Drive"),
    ("icloud", "iCloud Drive"),
    ("mobile documents", "iCloud Drive"),
    ("box sync", "Box"),
    ("nextcloud", "Nextcloud"),
    ("owncloud", "ownCloud"),
    ("pcloud", "pCloud"),
)


def get_resource_path(relative: str) -> Path:
    """Resolve bundled read-only assets from source tree or PyInstaller `_MEIPASS`."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / relative
    return Path(__file__).resolve().parent.parent / relative


def get_user_data_dir() -> Path:
    """Return the per-user local application data directory (outside git repos/OneDrive)."""
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    return root / "LocalDNAAnalyzer"


def get_default_clinvar_db(for_write: bool = False) -> Path:
    """Resolve the local ClinVar SQLite DB path.

    Writes always target the per-user local AppData directory so neither a frozen `.exe`
    nor a git checkout is polluted. Reads check AppData first and fall back to a
    legacy repo `data/clinvar.db` when running from source.
    """
    app_db = get_user_data_dir() / "clinvar.db"
    is_frozen = bool(getattr(sys, "frozen", False))
    if for_write or is_frozen:
        return app_db
    if app_db.exists():
        return app_db
    legacy_db = Path(__file__).resolve().parent.parent / "data" / "clinvar.db"
    if legacy_db.exists():
        return legacy_db
    return app_db


def detect_cloud_sync_provider(path: Path) -> Optional[str]:
    """Detect if `path` resides inside a known cloud-synced folder (OneDrive, Dropbox, etc.)."""
    try:
        resolved = Path(path).expanduser().resolve()
    except OSError:
        resolved = Path(path).expanduser()

    resolved_str = str(resolved).lower()
    if sys.platform == "win32":
        for env_key in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
            env_val = os.environ.get(env_key, "").strip()
            if env_val:
                try:
                    env_resolved = str(Path(env_val).resolve()).lower()
                except OSError:
                    env_resolved = env_val.lower()
                if resolved_str == env_resolved or resolved_str.startswith(env_resolved + os.sep.lower()):
                    return "OneDrive"

    parts_low = [p.lower() for p in resolved.parts]
    for part in parts_low:
        for needle, label in _CLOUD_PART_MATCHES:
            if needle in part:
                return label
    return None


class TempPreviewManager:
    """Creates private temporary HTML previews and cleans them up on exit."""

    def __init__(self) -> None:
        self._paths: List[Path] = []
        atexit.register(self.cleanup)

    def create_preview(self, html_text: str) -> Path:
        fd, raw_path = tempfile.mkstemp(prefix="dna_preview_", suffix=".html")
        path = Path(raw_path)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(html_text)
            if os.name == "posix":
                os.chmod(path, 0o600)
        except Exception:
            try:
                path.unlink()
            except OSError:
                pass
            raise
        self._paths.append(path)
        return path

    def cleanup(self) -> None:
        remaining: List[Path] = []
        for path in self._paths:
            if path.exists():
                try:
                    path.unlink()
                except OSError:
                    remaining.append(path)
        self._paths = remaining
