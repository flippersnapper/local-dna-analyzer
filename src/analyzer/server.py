from __future__ import annotations

import codecs
import json
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Type

from analyzer.clinvar import (
    CLINVAR_URL,
    DEFAULT_CLINVAR_DB,
    build_clinvar_db,
    get_clinvar_status,
)
from analyzer.engine import DEFAULT_SNPS_PATH, analyze_bytes, analyze_file, analyze_stream
from analyzer.paths import get_resource_path
from analyzer.report import get_csp_policy, render_html_report

MAX_UPLOAD_BYTES = 250 * 1024 * 1024
MAX_EXPORT_BYTES = 50 * 1024 * 1024
DEFAULT_SAMPLE_PATH = get_resource_path("tests/sample_myheritage.csv")
_ALLOWED_LOCAL_HOSTS = frozenset(("", "127.0.0.1", "localhost", "[::1]"))
_ALLOWED_ORIGIN_HOSTS = frozenset(("127.0.0.1", "localhost", "::1"))


def iter_bounded_lines(
    rfile: Any,
    content_length: int,
    chunk_size: int = 65536,
    prefix: bytes = b"",
) -> Iterator[str]:
    """Stream-decode lines from an HTTP socket bounded strictly by `content_length`."""
    decoder = codecs.getincrementaldecoder("utf-8-sig")(errors="replace")
    remaining = content_length
    buf = ""

    if prefix:
        text = decoder.decode(prefix, final=False)
        if text:
            buf += text
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                yield line + "\n"

    while remaining > 0:
        to_read = chunk_size if remaining > chunk_size else remaining
        chunk = rfile.read(to_read)
        if not chunk:
            break
        remaining -= len(chunk)
        text = decoder.decode(chunk, final=False)
        if text:
            buf += text
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                yield line + "\n"

    tail = decoder.decode(b"", final=True)
    if tail:
        buf += tail
    if buf:
        yield buf


class _ClinVarTaskState:
    """Thread-safe coordinator for background ClinVar SQLite downloads."""

    def __init__(self, db_path: Path, source: str) -> None:
        self.db_path = Path(db_path)
        self.source = source
        self._lock = threading.Lock()
        self._updating = False
        self._error: Optional[str] = None
        self._progress: Dict[str, Any] = {
            "stage": "idle",
            "scanned_rows": 0,
            "stored_rows": 0,
        }

    def snapshot(self) -> Dict[str, Any]:
        stats = get_clinvar_status(self.db_path)
        with self._lock:
            return {
                "installed": stats["installed"],
                "updating": self._updating,
                "progress": dict(self._progress),
                "error": self._error,
                "stats": stats,
            }

    def start_update(self) -> Dict[str, Any]:
        with self._lock:
            if self._updating:
                stats = get_clinvar_status(self.db_path)
                return {
                    "installed": stats["installed"],
                    "updating": True,
                    "progress": dict(self._progress),
                    "error": self._error,
                    "stats": stats,
                }
            self._updating = True
            self._error = None
            self._progress = {"stage": "starting", "scanned_rows": 0, "stored_rows": 0}

        thread = threading.Thread(target=self._run_update, daemon=True)
        thread.start()
        return self.snapshot()

    def _run_update(self) -> None:
        def _cb(info: Dict[str, Any]) -> None:
            with self._lock:
                self._progress = dict(info)

        try:
            build_clinvar_db(self.db_path, source=self.source, progress_cb=_cb)
        except Exception as exc:
            with self._lock:
                self._error = str(exc)
                self._progress = {
                    **self._progress,
                    "stage": "error",
                }
        finally:
            with self._lock:
                self._updating = False


class LocalDNAHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        RequestHandlerClass: Type[BaseHTTPRequestHandler],
        *,
        snps_path: Path,
        clinvar_db_path: Path,
        sample_path: Path,
        clinvar_source: str,
        quiet: bool = False,
    ) -> None:
        self.snps_path = Path(snps_path)
        self.clinvar_db_path = Path(clinvar_db_path)
        self.sample_path = Path(sample_path)
        self.clinvar_state = _ClinVarTaskState(self.clinvar_db_path, clinvar_source)
        self.quiet = quiet
        super().__init__(server_address, RequestHandlerClass)


class DNAAnalyzerRequestHandler(BaseHTTPRequestHandler):
    server: LocalDNAHTTPServer
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        if not self.server.quiet:
            super().log_message(format, *args)

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        csp: Optional[str] = None,
    ) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if csp:
                self.send_header("Content-Security-Policy", csp)
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def _send_json(self, status: int, payload: Any) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, data, "application/json; charset=utf-8")

    def _read_content_length(self, max_bytes: int) -> Optional[int]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            self._send_json(
                HTTPStatus.LENGTH_REQUIRED,
                {"error": "Content-Length header is required."},
            )
            return None
        try:
            length = int(raw_len)
        except ValueError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "Invalid Content-Length header."},
            )
            return None
        if length < 0:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Negative Content-Length."})
            return None
        if length > max_bytes:
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"error": f"Payload exceeds {max_bytes // (1024 * 1024)} MB local limit."},
            )
            return None
        return length

    def _check_local_headers(self, is_post: bool) -> bool:
        """Enforce loopback Host and Origin/Referer checks to prevent DNS rebinding and CSRF."""
        host_header = (self.headers.get("Host") or "").strip().lower()
        if host_header.startswith("["):
            host_only = host_header.split("]", 1)[0] + "]"
        else:
            host_only = host_header.split(":", 1)[0]

        if host_only not in _ALLOWED_LOCAL_HOSTS:
            self._send_json(
                HTTPStatus.FORBIDDEN,
                {"error": "Rejected non-local Host header."},
            )
            return False

        if is_post:
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                parsed = urllib.parse.urlsplit(origin)
                if (
                    parsed.scheme != "http"
                    or (parsed.hostname or "").lower() not in _ALLOWED_ORIGIN_HOSTS
                ):
                    self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"error": "Rejected non-local Origin header."},
                    )
                    return False
            else:
                referer = (self.headers.get("Referer") or "").strip()
                if referer:
                    parsed = urllib.parse.urlsplit(referer)
                    if (
                        parsed.scheme != "http"
                        or (parsed.hostname or "").lower() not in _ALLOWED_ORIGIN_HOSTS
                    ):
                        self._send_json(
                            HTTPStatus.FORBIDDEN,
                            {"error": "Rejected non-local Referer header."},
                        )
                        return False
        return True

    def do_GET(self) -> None:
        if not self._check_local_headers(is_post=False):
            return
        path = urllib.parse.urlsplit(self.path).path
        if path in ("/", "/index.html"):
            snap = self.server.clinvar_state.snapshot()
            html = render_html_report(
                None,
                web_mode=True,
                clinvar_status=snap,
            ).encode("utf-8")
            self._send_bytes(
                HTTPStatus.OK,
                html,
                "text/html; charset=utf-8",
                csp=get_csp_policy(web_mode=True),
            )
            return

        if path == "/api/clinvar/status":
            self._send_json(HTTPStatus.OK, self.server.clinvar_state.snapshot())
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:
        if not self._check_local_headers(is_post=True):
            return
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/analyze":
            length = self._read_content_length(MAX_UPLOAD_BYTES)
            if length is None:
                return
            raw_name = self.headers.get("X-Filename", "uploaded_dna.csv")
            decoded_name = urllib.parse.unquote(raw_name)
            safe_name = Path(decoded_name).name or "uploaded_dna.csv"
            try:
                head = self.rfile.read(min(4, length)) if length > 0 else b""
                remaining = length - len(head)
                if head[:4] == b"PK\x03\x04" or head[:2] == b"\x1f\x8b":
                    rest = self.rfile.read(remaining) if remaining > 0 else b""
                    report = analyze_bytes(
                        head + rest,
                        filename=safe_name,
                        snps_path=self.server.snps_path,
                        clinvar_db_path=self.server.clinvar_db_path,
                    )
                else:
                    lines = iter_bounded_lines(self.rfile, remaining, prefix=head)
                    report = analyze_stream(
                        lines,
                        filename=safe_name,
                        snps_path=self.server.snps_path,
                        clinvar_db_path=self.server.clinvar_db_path,
                    )
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, report)
            return

        if path == "/api/analyze-sample":
            # Drain empty/optional request body cleanly on keep-alive connections
            raw_len = self.headers.get("Content-Length")
            if raw_len and raw_len.isdigit() and int(raw_len) > 0:
                self.rfile.read(min(int(raw_len), 65536))
            if not self.server.sample_path.exists():
                self._send_json(
                    HTTPStatus.NOT_FOUND,
                    {"error": "Synthetic sample file not found."},
                )
                return
            report = analyze_file(
                self.server.sample_path,
                snps_path=self.server.snps_path,
                clinvar_db_path=self.server.clinvar_db_path,
            )
            self._send_json(HTTPStatus.OK, report)
            return

        if path == "/api/clinvar/update":
            raw_len = self.headers.get("Content-Length")
            if raw_len and raw_len.isdigit() and int(raw_len) > 0:
                self.rfile.read(min(int(raw_len), 65536))
            snap = self.server.clinvar_state.start_update()
            self._send_json(HTTPStatus.ACCEPTED, snap)
            return

        if path == "/api/export-html":
            length = self._read_content_length(MAX_EXPORT_BYTES)
            if length is None:
                return
            body = self.rfile.read(length)
            try:
                report_data = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid report JSON: {exc}"})
                return
            if not isinstance(report_data, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Expected JSON object."})
                return
            html = render_html_report(report_data, web_mode=False).encode("utf-8")
            self._send_bytes(
                HTTPStatus.OK,
                html,
                "text/html; charset=utf-8",
                csp=get_csp_policy(web_mode=False),
            )
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})


def create_server(
    port: int = 8765,
    *,
    snps_path: Path = DEFAULT_SNPS_PATH,
    clinvar_db_path: Path = DEFAULT_CLINVAR_DB,
    sample_path: Path = DEFAULT_SAMPLE_PATH,
    clinvar_source: str = CLINVAR_URL,
    quiet: bool = False,
) -> LocalDNAHTTPServer:
    """Create the local 127.0.0.1 HTTP server for the drag-and-drop DNA analyzer UI."""
    return LocalDNAHTTPServer(
        ("127.0.0.1", port),
        DNAAnalyzerRequestHandler,
        snps_path=snps_path,
        clinvar_db_path=clinvar_db_path,
        sample_path=sample_path,
        clinvar_source=clinvar_source,
        quiet=quiet,
    )
