from __future__ import annotations

import json
from typing import Any, Dict, Optional

from analyzer.engine import DISCLAIMER_TEXT, PHARMACOGENOMICS_LIMITATIONS

_CSP_WEB = (
    "default-src 'none'; "
    "script-src 'unsafe-inline'; "
    "style-src 'unsafe-inline'; "
    "connect-src 'self'; "
    "img-src 'self' data:; "
    "base-uri 'none'; "
    "form-action 'none'"
)

_CSP_STANDALONE = (
    "default-src 'none'; "
    "script-src 'unsafe-inline'; "
    "style-src 'unsafe-inline'; "
    "connect-src 'none'; "
    "img-src 'self' data:; "
    "base-uri 'none'; "
    "form-action 'none'"
)


def _safe_json_for_script(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False)
    return (
        raw.replace("</", "<\\/")
        .replace("<!--", "<\\!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def get_csp_policy(web_mode: bool) -> str:
    """Return the strict Content-Security-Policy header value for the given mode."""
    return _CSP_WEB if web_mode else _CSP_STANDALONE


def render_html_report(
    report_data: Optional[Dict[str, Any]],
    web_mode: bool = False,
    clinvar_status: Optional[Dict[str, Any]] = None,
) -> str:
    """Render a self-contained searchable HTML report or local drag-and-drop web UI."""
    csp = get_csp_policy(web_mode)
    if clinvar_status is None and report_data is not None:
        clinvar_status = report_data.get("clinvar_status")
    if clinvar_status is None:
        clinvar_status = {"installed": False, "grch37_variants": 0, "updated_at": None}

    initial_report_json = _safe_json_for_script(report_data)
    initial_clinvar_json = _safe_json_for_script(clinvar_status)
    initial_mode_json = _safe_json_for_script({"web_mode": web_mode})
    title = (
        "Local Privacy-First DNA Analyzer (GRCh37)"
        if web_mode
        else f"DNA Analysis Report - {(report_data or {}).get('filename', 'GRCh37')}"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<title>{_escape_html(title)}</title>
<style>
  :root {{
    --bg: #f2f8f5;
    --surface: #ffffff;
    --surface-alt: #eef7f3;
    --border: #cde5da;
    --border-accent: #00c878;
    --text: #0a221c;
    --muted: #4a6b60;
    --primary: #009e60;
    --primary-hover: #007a4a;
    --primary-soft: #e6fbf2;
    --neon: #00e68a;
    --hud-dark: #041b15;
    --hud-mid: #093529;
    --established-bg: #e6fbf2;
    --established-fg: #046c4e;
    --pathogenic-bg: #fee2e2;
    --pathogenic-fg: #b91c1c;
    --research-bg: #f0fdfa;
    --research-fg: #0f766e;
    --notable-bg: #fff1f2;
    --notable-border: #fecdd3;
    --notable-fg: #be123c;
    --moderate-bg: #fffbeb;
    --moderate-border: #fde68a;
    --moderate-fg: #b45309;
    --typical-bg: #e6fbf2;
    --typical-border: #86efac;
    --typical-fg: #047857;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --sans: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }}

  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: var(--sans);
    background-color: var(--bg);
    background-image:
      linear-gradient(to right, rgba(0, 158, 96, 0.055) 1px, transparent 1px),
      linear-gradient(to bottom, rgba(0, 158, 96, 0.055) 1px, transparent 1px);
    background-size: 28px 28px;
    color: var(--text);
    line-height: 1.5;
  }}
  .container {{
    max-width: 1180px;
    margin: 0 auto;
    padding: 20px 18px 56px;
  }}
  header.topbar {{
    background: linear-gradient(135deg, #041b15 0%, #093529 60%, #0e4a38 100%);
    color: #f4fbf7;
    padding: 22px 24px;
    border-radius: 14px;
    border: 1px solid rgba(0, 230, 138, 0.35);
    border-bottom: 3px solid #00e68a;
    box-shadow: 0 8px 28px rgba(4, 27, 21, 0.14);
    margin-bottom: 18px;
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 14px;
  }}
  .hud-tag {{
    font-family: var(--mono);
    font-size: 0.72rem;
    font-weight: 700;
    letter-spacing: 0.12em;
    color: #00e68a;
    margin-bottom: 4px;
  }}
  header.topbar h1 {{
    margin: 0 0 4px;
    font-size: 1.42rem;
    letter-spacing: -0.01em;
    color: #ffffff;
  }}
  header.topbar p {{
    margin: 0;
    font-size: 0.88rem;
    color: #b7ebd4;
  }}
  .privacy-pill {{
    background: rgba(0, 230, 138, 0.14);
    border: 1px solid rgba(0, 230, 138, 0.55);
    color: #86ffcb;
    font-family: var(--mono);
    padding: 6px 13px;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 700;
    white-space: nowrap;
  }}
  .banner {{
    border-radius: 10px;
    padding: 13px 16px;
    margin-bottom: 16px;
    font-size: 0.88rem;
    border: 1px solid;
  }}
  .banner-disclaimer {{
    background: #ffffff;
    border-color: var(--border);
    border-left: 4px solid #d97706;
    color: #334e45;
  }}
  .banner-warning {{
    background: #fff1f2;
    border-color: #fecdd3;
    border-left: 4px solid #be123c;
    color: #991b1b;
  }}
  .banner strong {{
    font-weight: 700;
    color: var(--text);
  }}
  .web-grid {{
    display: grid;
    grid-template-columns: 1.5fr 1fr;
    gap: 16px;
    margin-bottom: 18px;
  }}
  @media (max-width: 860px) {{
    .web-grid {{ grid-template-columns: 1fr; }}
  }}
  .panel {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 18px;
    box-shadow: 0 2px 8px rgba(6, 35, 27, 0.04);
  }}
  .dropzone {{
    border: 2px dashed #5ec99b;
    border-radius: 10px;
    padding: 24px 16px;
    text-align: center;
    background: var(--surface-alt);
    transition: border-color 0.15s, background 0.15s;
    cursor: pointer;
  }}
  .dropzone.dragover, .dropzone:hover {{
    border-color: var(--primary);
    background: var(--primary-soft);
  }}
  .dropzone h2 {{
    margin: 0 0 6px;
    font-size: 1.05rem;
  }}
  .dropzone p {{
    margin: 0 0 14px;
    font-size: 0.86rem;
    color: var(--muted);
  }}
  .btn-row {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    justify-content: center;
  }}
  .btn {{
    appearance: none;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
    padding: 8px 14px;
    border-radius: 8px;
    font-size: 0.86rem;
    font-weight: 600;
    cursor: pointer;
    font-family: var(--sans);
  }}
  .btn:hover:not(:disabled) {{
    background: var(--primary-soft);
    border-color: var(--border-accent);
  }}
  .btn:disabled {{
    opacity: 0.55;
    cursor: not-allowed;
  }}
  .btn-primary {{
    background: var(--primary);
    border-color: var(--primary-hover);
    color: #fff;
  }}
  .btn-primary:hover:not(:disabled) {{
    background: var(--primary-hover);
  }}
  .clinvar-panel h3 {{
    margin: 0 0 8px;
    font-size: 1rem;
  }}
  .clinvar-meta {{
    font-size: 0.85rem;
    color: var(--muted);
    margin: 0 0 12px;
  }}
  .status-line {{
    margin-top: 10px;
    font-size: 0.82rem;
    font-family: var(--mono);
    color: var(--primary-hover);
    font-weight: 600;
    min-height: 1.2em;
  }}
  .stats-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
    gap: 10px;
    margin-bottom: 18px;
  }}
  .stat-card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-top: 3px solid var(--border-accent);
    border-radius: 10px;
    padding: 12px 14px;
    box-shadow: 0 2px 8px rgba(6, 35, 27, 0.04);
  }}
  .stat-label {{
    font-family: var(--mono);
    font-size: 0.72rem;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--muted);
    font-weight: 700;
  }}
  .stat-val {{
    font-size: 1.28rem;
    font-weight: 700;
    color: var(--hud-dark);
    margin-top: 3px;
  }}
  .haplotypes {{
    margin-bottom: 20px;
  }}
  .section-heading {{
    font-size: 1.08rem;
    margin: 0 0 10px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }}
  .hap-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
    gap: 12px;
  }}
  .hap-card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px;
  }}
  .hap-card.impact-notable {{
    border-left: 4px solid var(--notable-fg);
  }}
  .hap-card.impact-moderate {{
    border-left: 4px solid var(--moderate-fg);
  }}
  .hap-card.impact-typical {{
    border-left: 4px solid var(--typical-fg);
  }}
  .hap-title {{
    font-weight: 700;
    font-size: 0.94rem;
    margin-bottom: 4px;
  }}
  .hap-result {{
    font-size: 0.95rem;
    font-weight: 700;
    margin-bottom: 6px;
  }}
  .hap-gts {{
    font-family: var(--mono);
    font-size: 0.78rem;
    color: var(--muted);
    margin-bottom: 6px;
  }}
  .hap-desc {{
    font-size: 0.84rem;
    color: var(--muted);
    margin: 0;
  }}
  .controls {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px;
    margin-bottom: 18px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }}
  .controls-top {{
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    align-items: center;
  }}
  .search-input {{
    flex: 1 1 280px;
    padding: 9px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    font-size: 0.92rem;
    font-family: var(--sans);
  }}
  .pill-row {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
  }}
  .pill {{
    border: 1px solid var(--border);
    background: var(--surface-alt);
    color: var(--text);
    padding: 5px 11px;
    border-radius: 999px;
    font-size: 0.8rem;
    font-weight: 600;
    cursor: pointer;
    font-family: var(--sans);
  }}
  .pill.active {{
    background: var(--primary);
    border-color: var(--primary);
    color: #fff;
  }}
  .category-group {{
    margin-bottom: 22px;
  }}
  .category-header {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 8px 4px;
    border-bottom: 2px solid var(--border);
    margin-bottom: 10px;
  }}
  .category-header h3 {{
    margin: 0;
    font-size: 1.06rem;
  }}
  .match-list {{
    display: flex;
    flex-direction: column;
    gap: 10px;
  }}
  .match-card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px 16px;
    box-shadow: 0 1px 4px rgba(6, 35, 27, 0.03);
    transition: border-color 0.15s;
  }}
  .match-card:hover {{
    border-color: var(--border-accent);
  }}
  .match-card.impact-notable {{
    border-left: 4px solid var(--notable-fg);
  }}
  .match-card.impact-moderate {{
    border-left: 4px solid var(--moderate-fg);
  }}
  .match-card.impact-typical {{
    border-left: 4px solid var(--typical-fg);
  }}
  .match-head {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: flex-start;
    gap: 10px;
    margin-bottom: 8px;
  }}
  .match-title-block {{
    display: flex;
    flex-direction: column;
    gap: 4px;
  }}
  .match-ids {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }}
  .rsid-code {{
    font-family: var(--mono);
    font-weight: 700;
    font-size: 0.94rem;
    background: #e6fbf2;
    color: #046c4e;
    border: 1px solid #9ae6c5;
    padding: 2px 7px;
    border-radius: 5px;
  }}
  .gene-tag {{
    font-weight: 700;
    font-size: 0.94rem;
  }}
  .coord-tag {{
    font-family: var(--mono);
    font-size: 0.8rem;
    color: var(--muted);
  }}
  .trait-name {{
    font-size: 0.95rem;
    font-weight: 600;
    color: var(--text);
  }}
  .badge-cluster {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
  }}
  .badge {{
    display: inline-block;
    padding: 3px 9px;
    border-radius: 999px;
    font-size: 0.76rem;
    font-weight: 700;
    white-space: nowrap;
  }}
  .badge-well-established {{
    background: var(--established-bg);
    color: var(--established-fg);
  }}
  .badge-clinvar-pathogenic {{
    background: var(--pathogenic-bg);
    color: var(--pathogenic-fg);
  }}
  .badge-research-association {{
    background: var(--research-bg);
    color: var(--research-fg);
  }}
  .result-box {{
    font-family: var(--mono);
    font-weight: 700;
    font-size: 0.92rem;
    padding: 4px 10px;
    border-radius: 6px;
    border: 1px solid;
  }}
  .result-notable {{
    background: var(--notable-bg);
    border-color: var(--notable-border);
    color: var(--notable-fg);
  }}
  .result-moderate {{
    background: var(--moderate-bg);
    border-color: var(--moderate-border);
    color: var(--moderate-fg);
  }}
  .result-typical {{
    background: var(--typical-bg);
    border-color: var(--typical-border);
    color: var(--typical-fg);
  }}
  .gt-label {{
    font-weight: 700;
    font-size: 0.9rem;
    margin-bottom: 6px;
  }}
  .plain-callout {{
    background: #ecfdf5;
    border: 1px solid #a7f3d0;
    border-left: 4px solid #00c878;
    border-radius: 8px;
    padding: 9px 12px;
    font-size: 0.9rem;
    color: #063b2b;
    margin: 0 0 8px;
  }}
  .plain-callout strong {{
    color: #046c4e;
  }}
  .gt-summary {{
    font-size: 0.84rem;
    color: #475569;
    margin: 0 0 10px;
  }}
  .everyday-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
    gap: 12px;
  }}
  .everyday-card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px 16px;
  }}
  .everyday-card.impact-notable {{
    border-left: 4px solid var(--notable-fg);
  }}
  .everyday-card.impact-moderate {{
    border-left: 4px solid var(--moderate-fg);
  }}
  .everyday-card.impact-typical {{
    border-left: 4px solid var(--typical-fg);
  }}
  .everyday-card h3 {{
    margin: 0 0 10px;
    font-size: 0.98rem;
  }}
  .everyday-list {{
    margin: 0;
    padding-left: 18px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }}
  .everyday-list li {{
    font-size: 0.87rem;
    color: #243247;
  }}
  .everyday-topic {{
    font-weight: 700;
    color: var(--text);
  }}
  .match-foot {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
    font-size: 0.8rem;
    color: var(--muted);
    border-top: 1px solid #f1f5f9;
    padding-top: 8px;
  }}
  .ext-links {{
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
  }}
  .ext-links a {{
    color: var(--primary);
    text-decoration: none;
    font-weight: 600;
  }}
  .ext-links a:hover {{
    text-decoration: underline;
  }}
  .empty-state {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 28px;
    text-align: center;
    color: var(--muted);
  }}
  details.info-box {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px 16px;
    margin-bottom: 16px;
    font-size: 0.87rem;
  }}
  details.info-box summary {{
    cursor: pointer;
    font-weight: 700;
    color: var(--primary);
    list-style: none;
  }}
  details.info-box summary::-webkit-details-marker {{
    display: none;
  }}
  .info-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
    gap: 14px;
    margin-top: 12px;
    padding-top: 10px;
    border-top: 1px solid var(--border);
  }}
  .info-col h4 {{
    margin: 0 0 6px;
    font-size: 0.92rem;
    color: var(--text);
  }}
  .info-col p, .info-col li {{
    margin: 0 0 6px;
    color: #334155;
    font-size: 0.84rem;
  }}
  .info-col ul {{
    margin: 0;
    padding-left: 18px;
  }}
  .study-basis {{
    font-size: 0.8rem;
    color: var(--muted);
    margin: 0 0 8px;
  }}
  .badge-discordant {{
    background: #fef2f2;
    color: #991b1b;
    border: 1px solid #fecaca;
  }}
  .hidden {{ display: none !important; }}
</style>
</head>
<body>
<div class="container">
  <header class="topbar">
    <div>
      <div class="hud-tag">BIO-SCAN // LOCAL GENOMIC TERMINAL</div>
      <h1>Local Privacy-First DNA Analyzer</h1>
      <p id="header-subtitle">Supports MyHeritage, 23andMe, AncestryDNA, FTDNA, LivingDNA, VCF, .zip &amp; .gz &bull; GRCh37 (+) Reference</p>
    </div>
    <div class="privacy-pill">100% Local Processing &bull; Zero Uploads</div>
  </header>

  <div class="banner banner-disclaimer" role="note">
    <strong>Genotyping &amp; Clinical Limitation Disclaimer:</strong>
    {_escape_html(DISCLAIMER_TEXT)}
  </div>

  <details class="info-box">
    <summary>&#9432; How This Works (Empirical Study Comparison) &amp; DNA Privacy / Safety Guide (click to expand)</summary>
    <div class="info-grid">
      <div class="info-col">
        <h4>How It Works (Empirical Study Comparison)</h4>
        <ul>
          <li><strong>Local rsID &amp; Strand Lookup:</strong> Your file is read on your own device and matched by dbSNP identifier (<code>rsID</code>) or GRCh37 coordinate on the genomic forward (<code>+</code>) strand.</li>
          <li><strong>Comparison Against Published Studies:</strong> Each match compares your two DNA letters against peer-reviewed Genome-Wide Association Studies (GWAS), metabolic/enzyme studies, CPIC pharmacogenomics guidelines, and (if enabled) NCBI ClinVar submissions.</li>
          <li><strong>Probability &amp; Ancestry Caveats:</strong> Most trait markers are statistical tendencies measured in large research cohorts (often predominantly European or East Asian), not guarantees.</li>
        </ul>
      </div>
      <div class="info-col">
        <h4>Suggestions Only &amp; Drug-Gene Limits</h4>
        <p>Every food, habit, and medication note in this report is an <strong>educational suggestion</strong> based on published population research—not a diagnosis, meal prescription, or medical directive.</p>
        <p>{_escape_html(PHARMACOGENOMICS_LIMITATIONS)}</p>
      </div>
      <div class="info-col">
        <h4>Protecting Your DNA Sample</h4>
        <ul>
          <li><strong>Zero Uploads:</strong> This app binds strictly to <code>127.0.0.1</code> with <code>Host</code>/<code>Origin</code> checks and zero external scripts/fonts. Exported HTML reports enforce <code>connect-src 'none'</code>.</li>
          <li><strong>Drop the Original <code>.zip</code>:</strong> You can drop your provider's original <code>.zip</code> or <code>.gz</code> download directly without extracting a plaintext DNA file onto your disk.</li>
          <li><strong>Operational Hygiene:</strong> Keep raw DNA files and exported reports out of cloud-synced folders (OneDrive, iCloud, Dropbox, Google Drive), email, and Git repositories.</li>
        </ul>
      </div>
    </div>
  </details>

  <div id="build-warning-banner" class="banner banner-warning hidden" role="alert"></div>

  <section id="web-controls" class="web-grid {'hidden' if not web_mode else ''}">
    <div class="panel">
      <div id="dropzone" class="dropzone" tabindex="0">
        <h2>Drop your raw DNA file here (.csv, .txt, .tsv, .vcf, .zip, .gz)</h2>
        <p>Auto-detects MyHeritage, 23andMe, AncestryDNA, FTDNA, LivingDNA &amp; VCF strictly on 127.0.0.1 (~600k+ rows in &lt;2s).</p>
        <div class="btn-row">
          <button type="button" id="pick-file-btn" class="btn btn-primary">Choose DNA File</button>
          <button type="button" id="load-sample-btn" class="btn">Load Synthetic Sample</button>
          <button type="button" id="export-html-btn" class="btn" disabled>Export Standalone HTML</button>
        </div>
        <input id="file-input" type="file" accept=".csv,.txt,.tsv,.vcf,.gz,.zip,text/csv,text/plain,application/zip,application/gzip" class="hidden">
      </div>
      <div id="upload-status" class="status-line"></div>
    </div>

    <div class="panel clinvar-panel">
      <h3>Local NCBI ClinVar Index (GRCh37)</h3>
      <p id="clinvar-meta" class="clinvar-meta">Checking local database status...</p>
      <div class="btn-row" style="justify-content: flex-start;">
        <button type="button" id="update-clinvar-btn" class="btn btn-primary">Download / Update ClinVar DB</button>
      </div>
      <div id="clinvar-progress" class="status-line"></div>
    </div>
  </section>

  <main id="report-root" class="hidden">
    <section id="stats-grid" class="stats-grid"></section>

    <section id="everyday-section" class="haplotypes hidden">
      <h2 class="section-heading">Plain-English Guide (For Non-Professionals)</h2>
      <div id="everyday-grid" class="everyday-grid"></div>
    </section>

    <section id="haplotypes-section" class="haplotypes hidden">
      <h2 class="section-heading">Multi-SNP Composite Profiles</h2>
      <div id="haplotypes-grid" class="hap-grid"></div>
    </section>

    <section class="controls">
      <div class="controls-top">
        <input id="search-input" class="search-input" type="search" placeholder="Search RSID, gene, food (gluten, milk, red meat, seed oils, coffee), trait, or advice...">
        <button type="button" id="notable-toggle" class="pill">Notable / Carrier Only</button>
        <button type="button" id="clinvar-stars-toggle" class="pill hidden">ClinVar &ge; 2 Stars Only</button>
      </div>
      <div id="category-pills" class="pill-row"></div>
      <div id="evidence-pills" class="pill-row"></div>
    </section>

    <section id="results-container"></section>
  </main>

  <div id="no-report-placeholder" class="empty-state {'hidden' if report_data is not None else ''}">
    Drop a raw DNA file (<code>.csv</code>, <code>.txt</code>, <code>.tsv</code>, <code>.vcf</code>, <code>.zip</code>, or <code>.gz</code>) above—or click <strong>Load Synthetic Sample</strong>—to generate an interactive genetic report locally.
  </div>
</div>

<script id="initial-report-data" type="application/json">{initial_report_json}</script>
<script id="initial-clinvar-status" type="application/json">{initial_clinvar_json}</script>
<script id="initial-mode-config" type="application/json">{initial_mode_json}</script>
<script>
(function () {{
  "use strict";

  const CATEGORY_ORDER = [
    "Food, Nutrition & Taste",
    "Caffeine & Alcohol",
    "Health & Disease Risk",
    "Pharmacogenomics",
    "ClinVar Clinical Findings"
  ];
  const EVIDENCE_FILTERS = [
    "All Evidence",
    "ClinVar Pathogenic",
    "Well-Established",
    "Research Association"
  ];

  function parseEmbeddedJson(id) {{
    const el = document.getElementById(id);
    if (!el || !el.textContent) return null;
    try {{ return JSON.parse(el.textContent); }} catch (_e) {{ return null; }}
  }}

  function escHtml(val) {{
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }}

  function safeHttpsUrl(url) {{
    const s = String(url || "");
    return s.startsWith("https://") ? s : "#";
  }}

  function badgeClass(level) {{
    if (level === "ClinVar Pathogenic") return "badge-clinvar-pathogenic";
    if (level === "Well-Established") return "badge-well-established";
    return "badge-research-association";
  }}

  function impactClass(impact) {{
    if (impact === "notable") return "notable";
    if (impact === "moderate") return "moderate";
    return "typical";
  }}

  const state = {{
    report: parseEmbeddedJson("initial-report-data"),
    clinvar: parseEmbeddedJson("initial-clinvar-status") || {{}},
    mode: parseEmbeddedJson("initial-mode-config") || {{ web_mode: false }},
    search: "",
    category: "All Categories",
    evidence: "All Evidence",
    notableOnly: false,
    clinvarMin2Stars: false,
    lastFile: null,
    pollTimer: null
  }};

  const headerSubtitle = document.getElementById("header-subtitle");
  const buildWarnBanner = document.getElementById("build-warning-banner");
  const reportRoot = document.getElementById("report-root");
  const placeholder = document.getElementById("no-report-placeholder");
  const statsGrid = document.getElementById("stats-grid");
  const everydaySection = document.getElementById("everyday-section");
  const everydayGrid = document.getElementById("everyday-grid");
  const hapSection = document.getElementById("haplotypes-section");
  const hapGrid = document.getElementById("haplotypes-grid");
  const searchInput = document.getElementById("search-input");
  const notableToggle = document.getElementById("notable-toggle");
  const clinvarStarsToggle = document.getElementById("clinvar-stars-toggle");
  const categoryPills = document.getElementById("category-pills");
  const evidencePills = document.getElementById("evidence-pills");
  const resultsContainer = document.getElementById("results-container");

  function renderStats(report) {{
    const st = report.stats || {{}};
    const cards = [
      ["File", report.filename || "DNA File"],
      ["Format", st.detected_format || "CSV"],
      ["Detected Build", st.detected_build || report.genome_build || "GRCh37"],
      ["Total Rows", (st.total_rows || 0).toLocaleString()],
      ["Called SNPs", (st.called_rows || 0).toLocaleString()],
      ["No-Calls / Indels", (st.no_call_rows || 0).toLocaleString() + " / " + (st.indel_rows || 0).toLocaleString()],
      ["Parse Time", (st.parse_seconds != null ? st.parse_seconds.toFixed(3) + "s" : "-")],
      ["Curated Matches", (st.curated_matched || 0) + " / " + (st.curated_total || 0)],
      ["ClinVar Matches", (st.clinvar_matched || 0).toLocaleString()],
      ["Notable Findings", (st.notable_count || 0).toLocaleString()]
    ];
    statsGrid.innerHTML = cards.map(function (c) {{
      return '<div class="stat-card"><div class="stat-label">' + escHtml(c[0]) +
        '</div><div class="stat-val">' + escHtml(c[1]) + '</div></div>';
    }}).join("");
  }}

  function renderEverydayOverview(report) {{
    const cards = report.everyday_overview || [];
    if (!cards.length) {{
      everydaySection.classList.add("hidden");
      everydayGrid.innerHTML = "";
      return;
    }}
    everydaySection.classList.remove("hidden");
    everydayGrid.innerHTML = cards.map(function (c) {{
      const imp = impactClass(c.impact);
      const itemsHtml = (c.items || []).map(function (it) {{
        return '<li><span class="everyday-topic">' + escHtml(it.topic) + ':</span> ' + escHtml(it.text) + '</li>';
      }}).join("");
      return (
        '<div class="everyday-card impact-' + imp + '">' +
        '<h3>' + escHtml(c.title) + '</h3>' +
        '<ul class="everyday-list">' + itemsHtml + '</ul>' +
        '</div>'
      );
    }}).join("");
  }}

  function renderHaplotypes(report) {{
    const haps = report.haplotype_summaries || [];
    if (!haps.length) {{
      hapSection.classList.add("hidden");
      hapGrid.innerHTML = "";
      return;
    }}
    hapSection.classList.remove("hidden");
    hapGrid.innerHTML = haps.map(function (h) {{
      const imp = impactClass(h.impact);
      const plainHtml = h.everyday_takeaway
        ? '<p class="plain-callout"><strong>In Plain English:</strong> ' + escHtml(h.everyday_takeaway) + '</p>'
        : "";
      return (
        '<div class="hap-card impact-' + imp + '">' +
        '<div class="hap-title">' + escHtml(h.title) + '</div>' +
        '<div class="hap-result">' + escHtml(h.result) + '</div>' +
        '<div class="hap-gts">' + escHtml(h.genotypes) + '</div>' +
        plainHtml +
        '<p class="hap-desc"><strong>Genetics details:</strong> ' + escHtml(h.summary) + '</p>' +
        '</div>'
      );
    }}).join("");
  }}

  function renderFilterPills(report) {{
    const matches = report.matches || [];
    const catCounts = {{ "All Categories": matches.length }};
    const evCounts = {{ "All Evidence": matches.length }};
    matches.forEach(function (m) {{
      catCounts[m.category] = (catCounts[m.category] || 0) + 1;
      evCounts[m.evidence_level] = (evCounts[m.evidence_level] || 0) + 1;
    }});

    const cats = ["All Categories"].concat(CATEGORY_ORDER.filter(function (c) {{
      return (catCounts[c] || 0) > 0;
    }}));
    if (cats.indexOf(state.category) === -1) state.category = "All Categories";

    categoryPills.innerHTML = cats.map(function (c) {{
      const active = state.category === c ? " active" : "";
      return '<button type="button" class="pill' + active + '" data-cat="' + escHtml(c) + '">' +
        escHtml(c) + ' (' + (catCounts[c] || 0) + ')</button>';
    }}).join("");

    evidencePills.innerHTML = EVIDENCE_FILTERS.map(function (ev) {{
      const active = state.evidence === ev ? " active" : "";
      return '<button type="button" class="pill' + active + '" data-ev="' + escHtml(ev) + '">' +
        escHtml(ev) + ' (' + (evCounts[ev] || 0) + ')</button>';
    }}).join("");

    notableToggle.classList.toggle("active", state.notableOnly);
    const hasClinvar = matches.some(function (m) {{ return m.clinvar_stars != null; }});
    clinvarStarsToggle.classList.toggle("hidden", !hasClinvar);
    clinvarStarsToggle.classList.toggle("active", state.clinvarMin2Stars);
  }}

  function matchMatchesFilters(m) {{
    if (state.category !== "All Categories" && m.category !== state.category) return false;
    if (state.evidence !== "All Evidence" && m.evidence_level !== state.evidence) return false;
    if (state.notableOnly && m.impact === "typical") return false;
    if (state.clinvarMin2Stars && m.clinvar_stars != null && Number(m.clinvar_stars) < 2) return false;
    if (state.search) {{
      const q = state.search.toLowerCase();
      const coord = m.chromosome + ":" + m.position;
      const haystack = [
        m.rsid, coord, m.gene, m.category, m.trait,
        m.raw_result, m.normalized_result, m.genotype_label,
        m.everyday_takeaway, m.interpretation, m.study_basis, m.evidence_level
      ].join(" ").toLowerCase();
      if (haystack.indexOf(q) === -1) return false;
    }}
    return true;
  }}

  function renderMatchCard(m) {{
    const imp = impactClass(m.impact);
    const normNote = m.raw_result !== m.normalized_result
      ? " (norm: " + m.normalized_result + ")"
      : "";
    const starsHtml = m.clinvar_stars != null
      ? '<span class="badge" style="background:#f1f5f9;color:#334155;">ClinVar ' +
        escHtml(m.clinvar_stars) + '/4 stars</span>'
      : "";
    const discordantHtml = m.discordant_probe
      ? '<span class="badge badge-discordant">Discordant Duplicate Probes</span>'
      : "";

    const plainHtml = m.everyday_takeaway
      ? '<p class="plain-callout"><strong>In Plain English:</strong> ' + escHtml(m.everyday_takeaway) + '</p>'
      : "";
    const basisHtml = m.study_basis
      ? '<p class="study-basis"><strong>Empirical basis:</strong> ' + escHtml(m.study_basis) + '</p>'
      : "";

    const extraLinks = [];
    if (m.pubmed_url) {{
      extraLinks.push('<a href="' + safeHttpsUrl(m.pubmed_url) + '" target="_blank" rel="noopener noreferrer">PubMed</a>');
    }}
    if (m.gwas_url) {{
      extraLinks.push('<a href="' + safeHttpsUrl(m.gwas_url) + '" target="_blank" rel="noopener noreferrer">GWAS Catalog</a>');
    }}

    return (
      '<article class="match-card impact-' + imp + '">' +
        '<div class="match-head">' +
          '<div class="match-title-block">' +
            '<div class="match-ids">' +
              '<span class="rsid-code">' + escHtml(m.rsid) + '</span>' +
              '<span class="gene-tag">' + escHtml(m.gene) + '</span>' +
              '<span class="coord-tag">' + escHtml((state.report && state.report.genome_build) || "GRCh37") + ' chr' + escHtml(m.chromosome) + ':' + escHtml(m.position) + '</span>' +
            '</div>' +
            '<div class="trait-name">' + escHtml(m.trait) + '</div>' +
          '</div>' +
          '<div class="badge-cluster">' +
            '<span class="result-box result-' + imp + '">RESULT: ' + escHtml(m.raw_result) + escHtml(normNote) + '</span>' +
            '<span class="badge ' + badgeClass(m.evidence_level) + '">' + escHtml(m.evidence_level) + '</span>' +
            starsHtml +
            discordantHtml +
          '</div>' +
        '</div>' +
        '<div class="gt-label">' + escHtml(m.genotype_label) + '</div>' +
        plainHtml +
        '<p class="gt-summary"><strong>Technical details:</strong> ' + escHtml(m.interpretation) + '</p>' +
        basisHtml +
        '<div class="match-foot">' +
          '<span>Source: ' + escHtml(m.source || "Curated") + '</span>' +
          '<div class="ext-links">' +
            '<a href="' + safeHttpsUrl(m.snpedia_url) + '" target="_blank" rel="noopener noreferrer">SNPedia</a>' +
            '<a href="' + safeHttpsUrl(m.dbsnp_url) + '" target="_blank" rel="noopener noreferrer">NCBI dbSNP</a>' +
            '<a href="' + safeHttpsUrl(m.clinvar_url) + '" target="_blank" rel="noopener noreferrer">NCBI ClinVar</a>' +
            extraLinks.join("") +
          '</div>' +
        '</div>' +
      '</article>'
    );
  }}

  function renderMatches() {{
    const report = state.report;
    if (!report) return;
    renderFilterPills(report);
    const filtered = (report.matches || []).filter(matchMatchesFilters);
    if (!filtered.length) {{
      resultsContainer.innerHTML = '<div class="empty-state">No genetic matches match your current search or filter settings.</div>';
      return;
    }}

    const groups = {{}};
    filtered.forEach(function (m) {{
      if (!groups[m.category]) groups[m.category] = [];
      groups[m.category].push(m);
    }});

    const orderedCats = CATEGORY_ORDER.filter(function (c) {{ return groups[c] && groups[c].length; }});
    Object.keys(groups).forEach(function (c) {{
      if (orderedCats.indexOf(c) === -1) orderedCats.push(c);
    }});

    resultsContainer.innerHTML = orderedCats.map(function (cat) {{
      const items = groups[cat];
      const pgxBanner = (cat === "Pharmacogenomics" && report.pharmacogenomics_limitations)
        ? '<div class="banner banner-disclaimer" style="margin-bottom:10px;">' + escHtml(report.pharmacogenomics_limitations) + '</div>'
        : "";
      return (
        '<section class="category-group">' +
          '<div class="category-header">' +
            '<h3>' + escHtml(cat) + '</h3>' +
            '<span class="coord-tag">' + items.length + ' match' + (items.length === 1 ? '' : 'es') + '</span>' +
          '</div>' +
          pgxBanner +
          '<div class="match-list">' + items.map(renderMatchCard).join("") + '</div>' +
        '</section>'
      );
    }}).join("");
  }}

  function renderReport() {{
    const report = state.report;
    if (!report) {{
      reportRoot.classList.add("hidden");
      return;
    }}
    placeholder.classList.add("hidden");
    reportRoot.classList.remove("hidden");
    headerSubtitle.textContent =
      "File: " + (report.filename || "DNA") +
      " • Build: " + (report.genome_build || "GRCh37") +
      " (" + (report.strand || "+") + " strand)" +
      " • Generated: " + (report.generated_at || "");

    const warn = (report.stats || {{}}).build_warning;
    if (warn) {{
      buildWarnBanner.textContent = warn;
      buildWarnBanner.classList.remove("hidden");
    }} else {{
      buildWarnBanner.classList.add("hidden");
    }}

    const exportBtn = document.getElementById("export-html-btn");
    if (exportBtn) exportBtn.disabled = false;

    renderStats(report);
    renderEverydayOverview(report);
    renderHaplotypes(report);
    renderMatches();
  }}

  searchInput.addEventListener("input", function (e) {{
    state.search = e.target.value.trim();
    renderMatches();
  }});

  notableToggle.addEventListener("click", function () {{
    state.notableOnly = !state.notableOnly;
    renderMatches();
  }});

  clinvarStarsToggle.addEventListener("click", function () {{
    state.clinvarMin2Stars = !state.clinvarMin2Stars;
    renderMatches();
  }});

  categoryPills.addEventListener("click", function (e) {{
    const btn = e.target.closest("[data-cat]");
    if (!btn) return;
    state.category = btn.getAttribute("data-cat");
    renderMatches();
  }});

  evidencePills.addEventListener("click", function (e) {{
    const btn = e.target.closest("[data-ev]");
    if (!btn) return;
    state.evidence = btn.getAttribute("data-ev");
    renderMatches();
  }});

  // Web UI handlers (only active when web_mode is true)
  if (state.mode.web_mode) {{
    const dropzone = document.getElementById("dropzone");
    const fileInput = document.getElementById("file-input");
    const pickBtn = document.getElementById("pick-file-btn");
    const sampleBtn = document.getElementById("load-sample-btn");
    const exportBtn = document.getElementById("export-html-btn");
    const uploadStatus = document.getElementById("upload-status");
    const clinvarMeta = document.getElementById("clinvar-meta");
    const updateClinvarBtn = document.getElementById("update-clinvar-btn");
    const clinvarProgress = document.getElementById("clinvar-progress");

    function renderClinvarCard(st) {{
      if (!st) return;
      const stats = st.stats || st;
      if (stats.installed) {{
        const g38Text = stats.grch38_variants
          ? " + " + stats.grch38_variants.toLocaleString() + " GRCh38"
          : "";
        clinvarMeta.textContent =
          "Installed: " + (stats.grch37_variants || 0).toLocaleString() +
          " GRCh37" + g38Text + " clinical/drug variants (" + (stats.file_size_mb || 0) + " MB)" +
          (stats.updated_at ? " • Updated " + stats.updated_at : "");
      }} else {{
        clinvarMeta.textContent =
          "Not downloaded yet. Click below to stream NCBI ClinVar variant_summary.txt.gz (GRCh37 + GRCh38) into a local SQLite index in the background.";
      }}
      if (st.updating) {{
        updateClinvarBtn.disabled = true;
        const p = st.progress || {{}};
        clinvarProgress.textContent =
          "Updating (" + (p.stage || "working") + "): scanned " +
          (p.scanned_rows || 0).toLocaleString() + " rows, indexed " +
          (p.stored_rows || 0).toLocaleString() + " GRCh37 variants...";
      }} else {{
        updateClinvarBtn.disabled = false;
        if (st.error) {{
          clinvarProgress.textContent = "Update error: " + st.error;
        }} else if (st.just_finished) {{
          clinvarProgress.textContent = "ClinVar GRCh37 SQLite index ready.";
        }}
      }}
    }}

    async function analyzeFileObj(file) {{
      state.lastFile = file;
      uploadStatus.textContent = "Streaming and analyzing " + file.name + " locally...";
      try {{
        const resp = await fetch("/api/analyze", {{
          method: "POST",
          headers: {{ "X-Filename": encodeURIComponent(file.name) }},
          body: file
        }});
        const payload = await resp.json();
        if (!resp.ok) throw new Error(payload.error || "Analysis failed");
        state.report = payload;
        uploadStatus.textContent =
          "Done in " + payload.stats.parse_seconds + "s (" +
          payload.stats.total_rows.toLocaleString() + " rows scanned).";
        renderReport();
      }} catch (err) {{
        uploadStatus.textContent = "Error: " + err.message;
      }}
    }}

    async function loadSample() {{
      state.lastFile = null;
      uploadStatus.textContent = "Analyzing synthetic sample file...";
      try {{
        const resp = await fetch("/api/analyze-sample", {{ method: "POST" }});
        const payload = await resp.json();
        if (!resp.ok) throw new Error(payload.error || "Sample analysis failed");
        state.report = payload;
        uploadStatus.textContent = "Loaded synthetic MyHeritage test sample.";
        renderReport();
      }} catch (err) {{
        uploadStatus.textContent = "Error: " + err.message;
      }}
    }}

    async function pollClinvarStatus() {{
      try {{
        const resp = await fetch("/api/clinvar/status");
        const data = await resp.json();
        const wasUpdating = Boolean(state.clinvar && state.clinvar.updating);
        state.clinvar = data;
        if (wasUpdating && !data.updating && !data.error) {{
          data.just_finished = true;
          clearInterval(state.pollTimer);
          state.pollTimer = null;
          if (state.lastFile) {{
            analyzeFileObj(state.lastFile);
          }} else if (state.report && state.report.filename === "sample_myheritage.csv") {{
            loadSample();
          }}
        }} else if (!data.updating && state.pollTimer) {{
          clearInterval(state.pollTimer);
          state.pollTimer = null;
        }}
        renderClinvarCard(data);
      }} catch (_err) {{
        // Keep polling gracefully on transient error
      }}
    }}

    pickBtn.addEventListener("click", function (e) {{
      e.stopPropagation();
      fileInput.click();
    }});
    dropzone.addEventListener("click", function () {{ fileInput.click(); }});
    dropzone.addEventListener("dragover", function (e) {{
      e.preventDefault();
      dropzone.classList.add("dragover");
    }});
    dropzone.addEventListener("dragleave", function () {{
      dropzone.classList.remove("dragover");
    }});
    dropzone.addEventListener("drop", function (e) {{
      e.preventDefault();
      dropzone.classList.remove("dragover");
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {{
        analyzeFileObj(e.dataTransfer.files[0]);
      }}
    }});
    fileInput.addEventListener("change", function () {{
      if (fileInput.files && fileInput.files.length) {{
        analyzeFileObj(fileInput.files[0]);
      }}
    }});
    sampleBtn.addEventListener("click", function (e) {{
      e.stopPropagation();
      loadSample();
    }});
    exportBtn.addEventListener("click", async function (e) {{
      e.stopPropagation();
      if (!state.report) return;
      try {{
        const resp = await fetch("/api/export-html", {{
          method: "POST",
          headers: {{ "Content-Type": "application/json" }},
          body: JSON.stringify(state.report)
        }});
        if (!resp.ok) throw new Error("Failed to render HTML export");
        const htmlText = await resp.text();
        const blob = new Blob([htmlText], {{ type: "text/html;charset=utf-8" }});
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        const base = (state.report.filename || "dna_report").replace(/\\.[^.]+$/, "");
        a.href = url;
        a.download = base + "_report.html";
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
      }} catch (err) {{
        uploadStatus.textContent = "Export error: " + err.message;
      }}
    }});
    updateClinvarBtn.addEventListener("click", async function () {{
      try {{
        const resp = await fetch("/api/clinvar/update", {{ method: "POST" }});
        const data = await resp.json();
        state.clinvar = data;
        renderClinvarCard(data);
        if (!state.pollTimer) {{
          state.pollTimer = setInterval(pollClinvarStatus, 1000);
        }}
      }} catch (err) {{
        clinvarProgress.textContent = "Error starting ClinVar update: " + err.message;
      }}
    }});

    renderClinvarCard(state.clinvar);
    pollClinvarStatus();
  }}

  if (state.report) {{
    renderReport();
  }}
}})();
</script>
</body>
</html>
"""


def _escape_html(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )
