# Security & DNA Privacy Policy

## Local-Only Architecture
This project is engineered to keep sensitive genomic data **strictly on your own machine**:

1. **Zero Runtime Dependencies:** Built exclusively on the Python 3.9+ standard library (`tkinter`, `sqlite3`, `csv`, `gzip`, `zipfile`, `json`, `urllib`, plus optional `http.server`). You can audit the entire codebase in minutes. (PyInstaller is used only at build time to package `LocalDNAAnalyzer.exe`.)
2. **Native Desktop Mode (Zero Open Ports):** By default (`LocalDNAAnalyzer.exe` or `python src/dna_analyzer.py`), the app runs as a native desktop window with **no HTTP server and no open localhost port**.
3. **Optional Browser Fallback Hardening:** If you explicitly pass `--serve`, `src/analyzer/server.py` binds exclusively to `127.0.0.1` (never `0.0.0.0`), rejects non-loopback `Host` headers (mitigating DNS rebinding), and validates `Origin`/`Referer` headers on `POST` routes (mitigating cross-site localhost CSRF).
4. **Strict Content Security Policy (CSP) on HTML Reports:** Exported HTML reports enforce `connect-src 'none'` (`default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'`) — exported reports cannot make any network requests at all.
5. **Cloud-Sync & Temporary Preview Protection:** Saving an HTML report checks whether the destination resides inside OneDrive, Dropbox, Google Drive, iCloud Drive, Box, Nextcloud, or pCloud and warns you before writing. Temporary browser previews are written privately and automatically deleted when the app exits.
6. **AppData Database Isolation:** Optional NCBI ClinVar SQLite indexes (`clinvar.db`) are saved in your per-user local AppData directory (`%LOCALAPPDATA%\LocalDNAAnalyzer\clinvar.db` on Windows), never inside a git repository or cloud-synced Desktop.
7. **Bounded Archive Decompression:** `.zip` and `.gz` DNA uploads are capped at 250 MB uncompressed to prevent zip-bomb memory exhaustion.
8. **Optional Public Database Download Only:** The only outbound network request the app ever makes is when you explicitly click *Download / Update ClinVar DB* (or pass `--update-db`), which downloads the public NCBI `variant_summary.txt.gz` file. Zero user data or rsIDs are sent in that request.

## Personal Local Use Only (Do Not Host Publicly)
Do **not** deploy `src/dna_analyzer.py --serve` onto a public server, shared network host, or multi-tenant cloud instance. It is intended solely for single-user local execution.

## Handling Real DNA Samples Safely
- **Never attach real DNA files, `.db` indexes, or exported HTML reports to GitHub Issues, Discussions, or Pull Requests.** Always reproduce bugs using synthetic data such as `src/tests/sample_myheritage.csv`.
- **Open `.zip` directly:** You can open your provider's original `.zip`/`.gz` download directly instead of leaving extracted plaintext `.csv`/`.txt` files on disk.
- **Avoid cloud-synced folders:** Keep raw DNA downloads and exported reports out of OneDrive, iCloud Drive, Google Drive, Dropbox, and email attachments.

## Reporting a Vulnerability
If you find a security or privacy issue (such as XSS, CSP bypass, path traversal, or host/origin validation bypass), please open a private security advisory or report minimal reproduction steps without any real genomic data.
