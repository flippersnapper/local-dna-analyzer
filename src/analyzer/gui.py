from __future__ import annotations

import threading
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    _TK_AVAILABLE = True
except ImportError:  # pragma: no cover - headless Linux without python3-tk
    tk = None  # type: ignore[assignment]
    filedialog = None  # type: ignore[assignment]
    messagebox = None  # type: ignore[assignment]
    ttk = None  # type: ignore[assignment]
    _TK_AVAILABLE = False

from analyzer.clinvar import CLINVAR_URL, build_clinvar_db, get_clinvar_status
from analyzer.engine import (
    CATEGORY_ORDER,
    DEFAULT_SNPS_PATH,
    DISCLAIMER_TEXT,
    PHARMACOGENOMICS_LIMITATIONS,
    analyze_file,
)
from analyzer.paths import (
    TempPreviewManager,
    detect_cloud_sync_provider,
    get_default_clinvar_db,
    get_resource_path,
)
from analyzer.report import render_html_report

CYBER_MED_THEME: Dict[str, str] = {
    "bg": "#f2f8f5",
    "surface": "#ffffff",
    "surface_alt": "#eef7f3",
    "hud_dark": "#06231b",
    "hud_mid": "#0b3b2e",
    "neon": "#00e68a",
    "primary": "#009e60",
    "primary_hover": "#007a4a",
    "primary_soft": "#e6fbf2",
    "border": "#cde5da",
    "border_accent": "#00c878",
    "text": "#0a221c",
    "muted": "#4a6b60",
    "alert_fg": "#be123c",
    "alert_bg": "#fff1f2",
    "warn_fg": "#b45309",
    "warn_bg": "#fffbeb",
}


def filter_matches(
    matches: List[Dict[str, Any]],
    *,
    search_text: str = "",
    category: str = "All Categories",
    evidence: str = "All Evidence",
    notable_only: bool = False,
    min_2_stars: bool = False,
) -> List[Dict[str, Any]]:
    """Filter matched SNP dicts according to UI search/filter controls."""
    q = search_text.strip().lower()
    out: List[Dict[str, Any]] = []
    for m in matches:
        if category != "All Categories" and m.get("category") != category:
            continue
        if evidence != "All Evidence" and m.get("evidence_level") != evidence:
            continue
        if notable_only and m.get("impact") == "typical":
            continue
        if min_2_stars and m.get("clinvar_stars") is not None and int(m["clinvar_stars"]) < 2:
            continue
        if q:
            coord = f"{m.get('chromosome', '')}:{m.get('position', '')}"
            haystack = " ".join(
                str(x or "")
                for x in (
                    m.get("rsid"),
                    coord,
                    m.get("gene"),
                    m.get("category"),
                    m.get("trait"),
                    m.get("raw_result"),
                    m.get("normalized_result"),
                    m.get("genotype_label"),
                    m.get("everyday_takeaway"),
                    m.get("interpretation"),
                    m.get("study_basis"),
                    m.get("evidence_level"),
                )
            ).lower()
            if q not in haystack:
                continue
        out.append(m)
    return out


def format_clinvar_summary(status: Dict[str, Any]) -> str:
    """Format local ClinVar installation status for display in the desktop toolbar."""
    if not status.get("installed"):
        return "ClinVar DB: Not installed (optional — click Update ClinVar DB)"
    g37 = int(status.get("grch37_variants", 0))
    g38 = int(status.get("grch38_variants", 0))
    size_mb = status.get("file_size_mb", 0.0)
    if g38 > 0:
        return f"ClinVar DB: {g37:,} GRCh37 + {g38:,} GRCh38 variants ({size_mb} MB)"
    return f"ClinVar DB: {g37:,} GRCh37 variants ({size_mb} MB)"


class DNAAnalyzerApp:
    """100% local native desktop GUI (zero HTTP server, zero open port, zero uploads)."""

    def __init__(
        self,
        root: Any,
        *,
        snps_path: Path = DEFAULT_SNPS_PATH,
        clinvar_db_path: Optional[Path] = None,
        clinvar_source: str = CLINVAR_URL,
    ) -> None:
        self.root = root
        self.snps_path = Path(snps_path)
        self.read_db_path = (
            Path(clinvar_db_path)
            if clinvar_db_path is not None
            else get_default_clinvar_db(for_write=False)
        )
        self.write_db_path = (
            Path(clinvar_db_path)
            if clinvar_db_path is not None
            else get_default_clinvar_db(for_write=True)
        )
        self.clinvar_source = clinvar_source
        self.preview_mgr = TempPreviewManager()

        self.current_report: Optional[Dict[str, Any]] = None
        self.last_input_path: Optional[Path] = None
        self._filtered_matches: List[Dict[str, Any]] = []
        self._selected_match: Optional[Dict[str, Any]] = None
        self._sort_reverse: Dict[str, bool] = {}
        self.kpi_vars: Dict[str, Any] = {}

        self.root.title("Local Privacy-First DNA Analyzer // Bio-Genomic Terminal")
        self.root.geometry("1180x820")
        self.root.minsize(920, 650)
        self.root.configure(bg=CYBER_MED_THEME["bg"])
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._configure_styles()
        self._build_ui()
        self._refresh_clinvar_label()

    def _on_close(self) -> None:
        self.preview_mgr.cleanup()
        self.root.destroy()

    def _configure_styles(self) -> None:
        t = CYBER_MED_THEME
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure("TFrame", background=t["bg"])
        style.configure("Surface.TFrame", background=t["surface"])
        style.configure("Alt.TFrame", background=t["surface_alt"])

        style.configure("TLabel", background=t["bg"], foreground=t["text"], font=("Segoe UI", 9))
        style.configure("Surface.TLabel", background=t["surface"], foreground=t["text"], font=("Segoe UI", 9))
        style.configure("Muted.TLabel", background=t["surface"], foreground=t["muted"], font=("Consolas", 9))
        style.configure("Filter.TLabel", background=t["surface"], foreground=t["muted"], font=("Consolas", 9, "bold"))

        style.configure(
            "Primary.TButton",
            background=t["primary"],
            foreground="#ffffff",
            bordercolor=t["primary_hover"],
            lightcolor=t["neon"],
            darkcolor=t["primary_hover"],
            focuscolor=t["neon"],
            font=("Segoe UI", 9, "bold"),
            padding=(14, 7),
            relief="flat",
        )
        style.map(
            "Primary.TButton",
            background=[("disabled", "#9cc9b5"), ("pressed", t["primary_hover"]), ("active", "#00b870")],
            foreground=[("disabled", "#e8f3ee")],
        )

        style.configure(
            "Cyber.TButton",
            background=t["surface"],
            foreground=t["text"],
            bordercolor=t["primary"],
            lightcolor=t["border"],
            darkcolor=t["primary"],
            focuscolor=t["neon"],
            font=("Segoe UI", 9, "bold"),
            padding=(12, 7),
            relief="solid",
        )
        style.map(
            "Cyber.TButton",
            background=[("disabled", t["surface_alt"]), ("pressed", "#d2f4e5"), ("active", t["primary_soft"])],
            foreground=[("disabled", "#8aa59b"), ("active", t["hud_dark"])],
        )

        style.configure(
            "Link.TButton",
            background=t["surface_alt"],
            foreground="#046c4e",
            bordercolor=t["border"],
            focuscolor=t["neon"],
            font=("Consolas", 9, "bold"),
            padding=(10, 4),
            relief="solid",
        )
        style.map(
            "Link.TButton",
            background=[("pressed", "#b9eed7"), ("active", "#d2f4e5")],
            foreground=[("active", t["hud_dark"])],
        )

        style.configure(
            "TNotebook",
            background=t["bg"],
            borderwidth=0,
            tabmargins=(0, 0, 0, 0),
        )
        style.configure(
            "TNotebook.Tab",
            background=t["surface_alt"],
            foreground=t["muted"],
            bordercolor=t["border"],
            lightcolor=t["surface"],
            font=("Segoe UI", 9, "bold"),
            padding=(16, 8),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", t["hud_dark"]), ("active", t["primary_soft"])],
            foreground=[("selected", t["neon"]), ("active", t["text"])],
            expand=[("selected", (1, 1, 1, 0))],
        )

        style.configure(
            "TEntry",
            fieldbackground=t["surface"],
            foreground=t["text"],
            bordercolor=t["border"],
            lightcolor=t["primary"],
            insertcolor=t["primary"],
            padding=(6, 4),
        )
        style.configure(
            "TCombobox",
            fieldbackground=t["surface"],
            background=t["surface_alt"],
            foreground=t["text"],
            bordercolor=t["border"],
            arrowcolor=t["primary"],
            padding=(6, 4),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", t["surface"])],
            selectbackground=[("readonly", t["primary_soft"])],
            selectforeground=[("readonly", t["text"])],
        )
        style.configure(
            "TCheckbutton",
            background=t["surface"],
            foreground=t["text"],
            indicatorcolor=t["surface"],
            font=("Segoe UI", 9),
        )
        style.map(
            "TCheckbutton",
            indicatorcolor=[("selected", t["primary"]), ("active", t["primary_soft"])],
            background=[("active", t["surface"])],
        )

        style.configure(
            "Cyber.Treeview",
            background=t["surface"],
            fieldbackground=t["surface"],
            foreground=t["text"],
            bordercolor=t["border"],
            rowheight=28,
            font=("Segoe UI", 9),
        )
        style.map(
            "Cyber.Treeview",
            background=[("selected", t["primary"])],
            foreground=[("selected", "#ffffff")],
        )
        style.configure(
            "Cyber.Treeview.Heading",
            background=t["hud_dark"],
            foreground=t["neon"],
            bordercolor=t["hud_mid"],
            font=("Consolas", 9, "bold"),
            padding=(8, 6),
            relief="flat",
        )
        style.map(
            "Cyber.Treeview.Heading",
            background=[("active", t["hud_mid"])],
            foreground=[("active", "#ffffff")],
        )

        style.configure(
            "Vertical.TScrollbar",
            background=t["surface_alt"],
            troughcolor=t["bg"],
            bordercolor=t["border"],
            arrowcolor=t["primary"],
        )

    def _build_ui(self) -> None:
        t = CYBER_MED_THEME

        # Top HUD Header (full-width dark obsidian-emerald medical strip)
        hud_wrap = tk.Frame(self.root, bg=t["hud_dark"])
        hud_wrap.pack(fill=tk.X)

        hud = tk.Frame(hud_wrap, bg=t["hud_dark"], padx=18, pady=12)
        hud.pack(fill=tk.X)

        left_hud = tk.Frame(hud, bg=t["hud_dark"])
        left_hud.pack(side=tk.LEFT, fill=tk.Y)

        title_row = tk.Frame(left_hud, bg=t["hud_dark"])
        title_row.pack(anchor=tk.W)
        tk.Label(
            title_row,
            text="[ + ]",
            bg=t["hud_mid"],
            fg=t["neon"],
            font=("Consolas", 11, "bold"),
            padx=7,
            pady=2,
            highlightbackground=t["border_accent"],
            highlightthickness=1,
        ).pack(side=tk.LEFT, padx=(0, 10))
        tk.Label(
            title_row,
            text="LOCAL DNA ANALYZER",
            bg=t["hud_dark"],
            fg="#ffffff",
            font=("Segoe UI", 14, "bold"),
        ).pack(side=tk.LEFT)
        tk.Label(
            left_hud,
            text="BIO-GENOMIC TERMINAL  //  100% OFFLINE  //  ZERO PORTS  //  ZERO UPLOADS",
            bg=t["hud_dark"],
            fg=t["neon"],
            font=("Consolas", 8, "bold"),
        ).pack(anchor=tk.W, pady=(4, 0))

        self.clinvar_var = tk.StringVar(value="")
        pill_box = tk.Frame(
            hud,
            bg=t["hud_mid"],
            highlightbackground=t["border_accent"],
            highlightthickness=1,
            padx=12,
            pady=6,
        )
        pill_box.pack(side=tk.RIGHT, padx=(12, 0))
        tk.Label(
            pill_box,
            text="CLINVAR INDEX STATUS",
            bg=t["hud_mid"],
            fg=t["neon"],
            font=("Consolas", 7, "bold"),
        ).pack(anchor=tk.E)
        tk.Label(
            pill_box,
            textvariable=self.clinvar_var,
            bg=t["hud_mid"],
            fg="#d8fff0",
            font=("Consolas", 9, "bold"),
        ).pack(anchor=tk.E)

        tk.Frame(hud_wrap, bg=t["neon"], height=2).pack(fill=tk.X)

        outer = ttk.Frame(self.root, padding=(16, 12, 16, 14))
        outer.pack(fill=tk.BOTH, expand=True)

        # Medical Disclaimer strip (white sterile card + left bio-emerald/amber rail)
        disc_frame = tk.Frame(
            outer,
            bg=t["surface"],
            highlightbackground=t["border"],
            highlightthickness=1,
        )
        disc_frame.pack(fill=tk.X, pady=(0, 10))
        tk.Frame(disc_frame, bg="#d97706", width=5).pack(side=tk.LEFT, fill=tk.Y)
        tk.Label(
            disc_frame,
            text=f"CLINICAL ADVISORY  //  {DISCLAIMER_TEXT}",
            bg=t["surface"],
            fg="#334e45",
            justify=tk.LEFT,
            wraplength=1080,
            padx=12,
            pady=8,
            font=("Segoe UI", 8),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Cyber Command Bar
        cmd_panel = tk.Frame(
            outer,
            bg=t["surface"],
            highlightbackground=t["border"],
            highlightthickness=1,
            padx=10,
            pady=8,
        )
        cmd_panel.pack(fill=tk.X, pady=(0, 8))

        self.open_btn = ttk.Button(
            cmd_panel, text="> OPEN DNA FILE...", style="Primary.TButton", command=self._choose_file
        )
        self.open_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.sample_btn = ttk.Button(
            cmd_panel, text="LOAD SAMPLE", style="Cyber.TButton", command=self._load_sample
        )
        self.sample_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.clinvar_btn = ttk.Button(
            cmd_panel, text="UPDATE CLINVAR DB", style="Cyber.TButton", command=self._update_clinvar
        )
        self.clinvar_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.save_html_btn = ttk.Button(
            cmd_panel,
            text="SAVE HTML REPORT...",
            style="Cyber.TButton",
            command=self._save_html,
            state=tk.DISABLED,
        )
        self.save_html_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.preview_btn = ttk.Button(
            cmd_panel,
            text="BROWSER PREVIEW",
            style="Cyber.TButton",
            command=self._preview_html,
            state=tk.DISABLED,
        )
        self.preview_btn.pack(side=tk.LEFT)

        # Dark-emerald Telemetry Status Bar
        status_bar = tk.Frame(
            outer,
            bg="#092d23",
            highlightbackground=t["border_accent"],
            highlightthickness=1,
            padx=10,
            pady=5,
        )
        status_bar.pack(fill=tk.X, pady=(0, 10))
        tk.Label(
            status_bar,
            text="SYS //",
            bg="#092d23",
            fg=t["neon"],
            font=("Consolas", 9, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 8))
        self.status_var = tk.StringVar(
            value="READY. Open a MyHeritage, 23andMe, AncestryDNA, FTDNA, LivingDNA, VCF, .zip, or .gz file."
        )
        tk.Label(
            status_bar,
            textvariable=self.status_var,
            bg="#092d23",
            fg=t["primary_soft"],
            font=("Consolas", 9),
            anchor=tk.W,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Notebook tabs
        self.notebook = ttk.Notebook(outer)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        self.tab_guide = ttk.Frame(self.notebook, style="Surface.TFrame", padding=12)
        self.tab_profiles = ttk.Frame(self.notebook, style="Surface.TFrame", padding=12)
        self.tab_markers = ttk.Frame(self.notebook, style="Surface.TFrame", padding=12)
        self.tab_safety = ttk.Frame(self.notebook, style="Surface.TFrame", padding=12)

        self.notebook.add(self.tab_guide, text="Plain-English Guide")
        self.notebook.add(self.tab_profiles, text="Multi-SNP & Drug Profiles")
        self.notebook.add(self.tab_markers, text="All Markers")
        self.notebook.add(self.tab_safety, text="How It Works & Safety")

        self._build_guide_tab()
        self._build_profiles_tab()
        self._build_markers_tab()
        self._build_safety_tab()

    def _make_readonly_text(self, parent: Any, height: Optional[int] = None) -> Any:
        t = CYBER_MED_THEME
        frame = tk.Frame(
            parent,
            bg=t["surface"],
            highlightbackground=t["border"],
            highlightthickness=1,
        )
        frame.pack(fill=tk.BOTH, expand=True)
        kwargs: Dict[str, Any] = {
            "wrap": tk.WORD,
            "font": ("Segoe UI", 10),
            "padx": 14,
            "pady": 10,
            "bg": t["surface"],
            "fg": t["text"],
            "selectbackground": t["primary_soft"],
            "selectforeground": t["text"],
            "relief": tk.FLAT,
            "bd": 0,
        }
        if height is not None:
            kwargs["height"] = height
        txt = tk.Text(frame, **kwargs)
        scroll = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=txt.yview)
        txt.configure(yscrollcommand=scroll.set)
        txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        txt.tag_configure(
            "h1",
            font=("Segoe UI", 12, "bold"),
            foreground="#046c4e",
            spacing1=6,
            spacing3=4,
        )
        txt.tag_configure(
            "h2",
            font=("Segoe UI", 10, "bold"),
            foreground=t["hud_mid"],
            spacing1=8,
            spacing3=2,
        )
        txt.tag_configure(
            "warn",
            font=("Segoe UI", 9, "bold"),
            background=t["alert_bg"],
            foreground=t["alert_fg"],
            lmargin1=8,
            lmargin2=8,
            spacing1=4,
            spacing3=4,
        )
        txt.tag_configure(
            "plain",
            font=("Segoe UI", 10),
            background=t["primary_soft"],
            foreground="#063b2b",
            lmargin1=10,
            lmargin2=10,
            spacing1=4,
            spacing3=4,
        )
        txt.tag_configure("meta", font=("Consolas", 9), foreground=t["muted"])
        txt.configure(state=tk.DISABLED)
        return txt

    def _build_guide_tab(self) -> None:
        t = CYBER_MED_THEME
        kpi_row = tk.Frame(self.tab_guide, bg=t["surface"])
        kpi_row.pack(fill=tk.X, pady=(0, 8))

        specs = (
            ("build", "FORMAT / BUILD", "STANDBY"),
            ("rows", "SCANNED ROWS", "0"),
            ("curated", "CURATED HITS", "0 / 0"),
            ("clinvar", "CLINVAR HITS", "0"),
            ("notable", "NOTABLE ALERTS", "0"),
        )
        for idx, (key, title, default_val) in enumerate(specs):
            var = tk.StringVar(value=default_val)
            self.kpi_vars[key] = var
            card = tk.Frame(
                kpi_row,
                bg=t["surface_alt"],
                highlightbackground=t["border"],
                highlightthickness=1,
            )
            pad_r = 0 if idx == len(specs) - 1 else 8
            card.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, pad_r))
            tk.Frame(card, bg=t["border_accent"], height=3).pack(fill=tk.X)
            body = tk.Frame(card, bg=t["surface_alt"], padx=10, pady=6)
            body.pack(fill=tk.BOTH, expand=True)
            tk.Label(
                body,
                text=title,
                bg=t["surface_alt"],
                fg=t["muted"],
                font=("Consolas", 8, "bold"),
            ).pack(anchor=tk.W)
            tk.Label(
                body,
                textvariable=var,
                bg=t["surface_alt"],
                fg=t["hud_dark"],
                font=("Segoe UI", 11, "bold"),
            ).pack(anchor=tk.W, pady=(2, 0))

        self.stats_var = tk.StringVar(value="Telemetry standby — no DNA file loaded yet.")
        ttk.Label(
            self.tab_guide,
            textvariable=self.stats_var,
            style="Muted.TLabel",
        ).pack(fill=tk.X, pady=(0, 8))

        self.guide_text = self._make_readonly_text(self.tab_guide)
        self._set_text(
            self.guide_text,
            [
                ("Bio-Genomic Terminal Ready\n", "h1"),
                (
                    "Click '> OPEN DNA FILE...' (drop or select your provider's original .zip without unpacking) "
                    "or 'LOAD SAMPLE' to generate your plain-English report completely offline.\n",
                    None,
                ),
            ],
        )

    def _build_profiles_tab(self) -> None:
        self.profiles_text = self._make_readonly_text(self.tab_profiles)
        self._set_text(
            self.profiles_text,
            [
                ("Multi-SNP & Pharmacogenomics Profiles\n", "h1"),
                (f"{PHARMACOGENOMICS_LIMITATIONS}\n", "warn"),
            ],
        )

    def _build_markers_tab(self) -> None:
        t = CYBER_MED_THEME
        filt = tk.Frame(
            self.tab_markers,
            bg=t["surface_alt"],
            highlightbackground=t["border"],
            highlightthickness=1,
            padx=10,
            pady=8,
        )
        filt.pack(fill=tk.X, pady=(0, 8))

        tk.Label(filt, text="SEARCH:", bg=t["surface_alt"], fg=t["muted"], font=("Consolas", 9, "bold")).pack(
            side=tk.LEFT
        )
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_args: self._apply_marker_filters())
        ttk.Entry(filt, textvariable=self.search_var, width=26).pack(side=tk.LEFT, padx=(6, 12))

        tk.Label(filt, text="CATEGORY:", bg=t["surface_alt"], fg=t["muted"], font=("Consolas", 9, "bold")).pack(
            side=tk.LEFT
        )
        self.cat_var = tk.StringVar(value="All Categories")
        self.cat_combo = ttk.Combobox(
            filt,
            textvariable=self.cat_var,
            state="readonly",
            width=22,
            values=["All Categories", *CATEGORY_ORDER],
        )
        self.cat_combo.pack(side=tk.LEFT, padx=(6, 12))
        self.cat_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_marker_filters())

        tk.Label(filt, text="EVIDENCE:", bg=t["surface_alt"], fg=t["muted"], font=("Consolas", 9, "bold")).pack(
            side=tk.LEFT
        )
        self.ev_var = tk.StringVar(value="All Evidence")
        self.ev_combo = ttk.Combobox(
            filt,
            textvariable=self.ev_var,
            state="readonly",
            width=19,
            values=["All Evidence", "ClinVar Pathogenic", "Well-Established", "Research Association"],
        )
        self.ev_combo.pack(side=tk.LEFT, padx=(6, 12))
        self.ev_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_marker_filters())

        self.notable_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            filt, text="Notable/Carrier Only", variable=self.notable_var, command=self._apply_marker_filters
        ).pack(side=tk.LEFT, padx=(0, 8))

        self.min2_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            filt, text="ClinVar >= 2 Stars", variable=self.min2_var, command=self._apply_marker_filters
        ).pack(side=tk.LEFT)

        tree_frame = tk.Frame(
            self.tab_markers,
            bg=t["surface"],
            highlightbackground=t["border"],
            highlightthickness=1,
        )
        tree_frame.pack(fill=tk.BOTH, expand=True)
        cols = ("rsid", "gene", "coord", "result", "category", "evidence", "label")
        self.tree = ttk.Treeview(
            tree_frame, columns=cols, show="headings", height=12, style="Cyber.Treeview"
        )
        headings = {
            "rsid": ("RSID", 105),
            "gene": ("GENE", 120),
            "coord": ("POSITION", 135),
            "result": ("RESULT", 80),
            "category": ("CATEGORY", 165),
            "evidence": ("EVIDENCE", 135),
            "label": ("SUMMARY", 290),
        }
        for col, (title, width) in headings.items():
            self.tree.heading(col, text=title, command=lambda c=col: self._sort_tree(c))
            self.tree.column(col, width=width, anchor=tk.W)

        self.tree.tag_configure("even", background="#f6fbf8")
        self.tree.tag_configure("odd", background="#ffffff")
        self.tree.tag_configure("impact_notable", background="#fff1f2", foreground="#9f1239")
        self.tree.tag_configure("impact_moderate", background="#fffbeb", foreground="#92400e")

        t_scroll = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=t_scroll.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        t_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        detail_wrap = ttk.Frame(self.tab_markers, style="Surface.TFrame")
        detail_wrap.pack(fill=tk.X, pady=(8, 0))
        self.detail_text = self._make_readonly_text(detail_wrap, height=7)

        links_bar = tk.Frame(self.tab_markers, bg=t["surface"])
        links_bar.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(
            links_bar,
            text="EXTERNAL REFERENCE DATABASES:",
            style="Filter.TLabel",
        ).pack(side=tk.LEFT, padx=(0, 10))
        for label, key in (
            ("SNPedia", "snpedia_url"),
            ("NCBI dbSNP", "dbsnp_url"),
            ("NCBI ClinVar", "clinvar_url"),
            ("PubMed", "pubmed_url"),
            ("GWAS Catalog", "gwas_url"),
        ):
            ttk.Button(
                links_bar,
                text=label,
                style="Link.TButton",
                command=lambda k=key: self._open_selected_link(k),
            ).pack(side=tk.LEFT, padx=(0, 6))

    def _build_safety_tab(self) -> None:
        txt = self._make_readonly_text(self.tab_safety)
        self._set_text(
            txt,
            [
                ("How This App Works (Empirical Study Comparison)\n", "h1"),
                (
                    "1. Local Extraction: Your DNA file is streamed directly in memory on your device "
                    "without uploading anything. Unordered diploid letters (TC == CT), missing calls "
                    "(--, 00, ./.), indels (I/D), and duplicate chip probe conflicts are normalized.\n"
                    "2. Published Research Comparison: Your alleles (GRCh37 forward '+' strand) are compared "
                    "against peer-reviewed GWAS studies, metabolic enzyme research, CPIC guidelines, "
                    "and optional local NCBI ClinVar records (GRCh37 + GRCh38).\n"
                    "3. Suggestions Only: Every food, lifestyle, and medication takeaway is an educational "
                    "suggestion based on population averages—never a diagnosis or prescription.\n\n",
                    None,
                ),
                ("Safety of Your DNA Sample & Cloud-Trace Protection\n", "h1"),
                (
                    "- Native Desktop Mode opens ZERO local web ports (no localhost HTTP server).\n"
                    "- You can open your provider's original .zip or .gz file directly without leaving "
                    "unpacked plaintext DNA files on disk.\n"
                    "- Temporary Browser Previews are stored privately and automatically deleted when you "
                    "close this app.\n"
                    "- If you save an HTML report into OneDrive, Dropbox, Google Drive, or iCloud Drive, "
                    "this app warns you first so you do not accidentally sync DNA results to the cloud.\n"
                    "- Optional ClinVar SQLite DBs are stored in your per-user local AppData directory, "
                    "never inside a git repository.\n\n",
                    None,
                ),
                ("Pharmacogenomics & Array Limitations\n", "h1"),
                (f"{PHARMACOGENOMICS_LIMITATIONS}\n", "warn"),
            ],
        )

    def _set_text(self, widget: Any, segments: List[tuple[str, Optional[str]]]) -> None:
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        for text, tag in segments:
            if tag:
                widget.insert(tk.END, text, tag)
            else:
                widget.insert(tk.END, text)
        widget.configure(state=tk.DISABLED)

    def _refresh_clinvar_label(self) -> None:
        target = self.write_db_path if self.write_db_path.exists() else self.read_db_path
        st = get_clinvar_status(target)
        self.clinvar_var.set(format_clinvar_summary(st))

    def _choose_file(self) -> None:
        selected = filedialog.askopenfilename(
            title="Select Raw DNA Export (.zip, .csv, .txt, .tsv, .vcf, .gz)",
            filetypes=[
                ("DNA Files", "*.zip *.csv *.txt *.tsv *.vcf *.gz"),
                ("All Files", "*.*"),
            ],
        )
        if selected:
            self._run_analysis(Path(selected))

    def _load_sample(self) -> None:
        sample = get_resource_path("tests/sample_myheritage.csv")
        if not sample.exists():
            messagebox.showerror("Missing Sample", f"Sample file not found: {sample}")
            return
        self._run_analysis(sample)

    def _run_analysis(self, path: Path) -> None:
        self.last_input_path = path
        self.status_var.set(f"STREAMING {path.name} locally...")
        self.open_btn.configure(state=tk.DISABLED)
        self.sample_btn.configure(state=tk.DISABLED)

        db_to_use = self.write_db_path if self.write_db_path.exists() else self.read_db_path

        def _worker() -> None:
            try:
                report = analyze_file(
                    path,
                    snps_path=self.snps_path,
                    clinvar_db_path=db_to_use,
                )
            except Exception as exc:
                self.root.after(0, lambda: self._on_analysis_error(str(exc)))
                return
            self.root.after(0, lambda: self._on_analysis_done(report))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_analysis_error(self, message: str) -> None:
        self.open_btn.configure(state=tk.NORMAL)
        self.sample_btn.configure(state=tk.NORMAL)
        self.status_var.set(f"ERROR: {message}")
        messagebox.showerror("DNA Analysis Error", message)

    def _on_analysis_done(self, report: Dict[str, Any]) -> None:
        self.current_report = report
        self.open_btn.configure(state=tk.NORMAL)
        self.sample_btn.configure(state=tk.NORMAL)
        self.save_html_btn.configure(state=tk.NORMAL)
        self.preview_btn.configure(state=tk.NORMAL)

        st = report["stats"]
        if self.kpi_vars:
            self.kpi_vars["build"].set(str(st.get("detected_build", "GRCh37")))
            self.kpi_vars["rows"].set(f"{st['total_rows']:,}")
            self.kpi_vars["curated"].set(f"{st['curated_matched']} / {st['curated_total']}")
            self.kpi_vars["clinvar"].set(f"{st['clinvar_matched']:,}")
            self.kpi_vars["notable"].set(str(st["notable_count"]))

        self.stats_var.set(
            f"FILE: {report['filename']} | FORMAT: {st.get('detected_format')} | "
            f"CALLED: {st['called_rows']:,} | NO-CALL: {st['no_call_rows']:,} | "
            f"INDELS: {st['indel_rows']:,} | PARSE: {st['parse_seconds']:.3f}s"
        )
        self.status_var.set(
            f"COMPLETE: {report['filename']} in {st['parse_seconds']:.3f}s "
            f"({st['total_rows']:,} rows, {st['total_findings']} findings)."
        )

        # Render Plain-English Guide tab
        guide_segs: List[tuple[str, Optional[str]]] = []
        if st.get("build_warning"):
            guide_segs.append((f"WARNING: {st['build_warning']}\n\n", "warn"))
        for card in report.get("everyday_overview", []):
            guide_segs.append((f"{card['title']}\n", "h1"))
            for item in card.get("items", []):
                guide_segs.append((f"  - {item['topic']}: ", "h2"))
                guide_segs.append((f"{item['text']}\n", None))
            guide_segs.append(("\n", None))
        self._set_text(self.guide_text, guide_segs)

        # Render Multi-SNP & Drug Profiles tab
        prof_segs: List[tuple[str, Optional[str]]] = [
            (f"{report.get('pharmacogenomics_limitations', PHARMACOGENOMICS_LIMITATIONS)}\n\n", "warn")
        ]
        for hap in report.get("haplotype_summaries", []):
            prof_segs.append((f"{hap['title']} — {hap['result']}\n", "h1"))
            prof_segs.append((f"Genotypes: {hap['genotypes']}\n", "meta"))
            if hap.get("everyday_takeaway"):
                prof_segs.append((f"In Plain English: {hap['everyday_takeaway']}\n", "plain"))
            prof_segs.append((f"Genetics details: {hap['summary']}\n\n", None))
        self._set_text(self.profiles_text, prof_segs)

        self._apply_marker_filters()

    def _populate_tree_rows(self) -> None:
        for item_id in self.tree.get_children():
            self.tree.delete(item_id)
        build_label = (self.current_report or {}).get("genome_build", "GRCh37")
        for idx, m in enumerate(self._filtered_matches):
            coord = f"{build_label} chr{m['chromosome']}:{m['position']}"
            impact = m.get("impact")
            if impact == "notable":
                row_tag = "impact_notable"
            elif impact == "moderate":
                row_tag = "impact_moderate"
            else:
                row_tag = "even" if idx % 2 == 0 else "odd"
            self.tree.insert(
                "",
                tk.END,
                iid=str(idx),
                values=(
                    m["rsid"],
                    m["gene"],
                    coord,
                    m["raw_result"],
                    m["category"],
                    m["evidence_level"],
                    m["genotype_label"],
                ),
                tags=(row_tag,),
            )

    def _apply_marker_filters(self) -> None:
        if not self.current_report:
            return
        self._filtered_matches = filter_matches(
            self.current_report.get("matches", []),
            search_text=self.search_var.get(),
            category=self.cat_var.get(),
            evidence=self.ev_var.get(),
            notable_only=self.notable_var.get(),
            min_2_stars=self.min2_var.get(),
        )
        self._populate_tree_rows()
        if self._filtered_matches:
            self.tree.selection_set("0")
            self._show_match_detail(self._filtered_matches[0])
        else:
            self._selected_match = None
            self._set_text(self.detail_text, [("No markers match current filters.\n", None)])

    def _sort_tree(self, col: str) -> None:
        if not self._filtered_matches:
            return
        rev = not self._sort_reverse.get(col, False)
        self._sort_reverse[col] = rev
        key_map = {
            "rsid": lambda m: m["rsid"],
            "gene": lambda m: m["gene"],
            "coord": lambda m: (m["chromosome"], int(m["position"])),
            "result": lambda m: m["raw_result"],
            "category": lambda m: m["category"],
            "evidence": lambda m: m["evidence_level"],
            "label": lambda m: m["genotype_label"],
        }
        self._filtered_matches.sort(key=key_map[col], reverse=rev)
        self._populate_tree_rows()

    def _on_tree_select(self, _event: Any) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self._filtered_matches):
            self._show_match_detail(self._filtered_matches[idx])

    def _show_match_detail(self, m: Dict[str, Any]) -> None:
        self._selected_match = m
        segs: List[tuple[str, Optional[str]]] = [
            (f"{m['rsid']} | {m['gene']} | {m['trait']}\n", "h1"),
            (f"Result: {m['raw_result']} (normalized: {m['normalized_result']}) — {m['genotype_label']}\n", "meta"),
        ]
        if m.get("discordant_probe"):
            segs.append(("Warning: Duplicate probes on your DNA file disagreed at this marker.\n", "warn"))
        if m.get("everyday_takeaway"):
            segs.append((f"In Plain English: {m['everyday_takeaway']}\n", "plain"))
        segs.append((f"Technical details: {m['interpretation']}\n", None))
        if m.get("study_basis"):
            segs.append((f"Empirical basis: {m['study_basis']}\n", "meta"))
        self._set_text(self.detail_text, segs)

    def _open_selected_link(self, key: str) -> None:
        if not self._selected_match:
            return
        url = str(self._selected_match.get(key) or "")
        if url.startswith("https://"):
            webbrowser.open(url)

    def _save_html(self) -> None:
        if not self.current_report:
            return
        base = Path(self.current_report.get("filename", "dna")).stem
        chosen = filedialog.asksaveasfilename(
            title="Save Standalone Offline HTML Report",
            initialfile=f"{base}_report.html",
            defaultextension=".html",
            filetypes=[("HTML Report", "*.html")],
        )
        if not chosen:
            return
        out_path = Path(chosen)
        cloud = detect_cloud_sync_provider(out_path)
        if cloud:
            proceed = messagebox.askyesno(
                "Cloud-Synced Folder Warning",
                f"The selected folder appears to be synced to {cloud}:\n{out_path}\n\n"
                f"Saving an HTML DNA report here will upload it to {cloud}. Save anyway?",
            )
            if not proceed:
                return
        html = render_html_report(self.current_report, web_mode=False)
        out_path.write_text(html, encoding="utf-8")
        self.status_var.set(f"SAVED standalone offline HTML report to {out_path}")

    def _preview_html(self) -> None:
        if not self.current_report:
            return
        html = render_html_report(self.current_report, web_mode=False)
        preview_path = self.preview_mgr.create_preview(html)
        webbrowser.open(preview_path.as_uri())
        self.status_var.set(
            "PREVIEW opened in browser (auto-deleted when you close this app)."
        )

    def _update_clinvar(self) -> None:
        self.clinvar_btn.configure(state=tk.DISABLED)
        self.status_var.set("CONNECTING to NCBI ClinVar (GRCh37 + GRCh38)...")

        def _cb(info: Dict[str, Any]) -> None:
            stage = info.get("stage", "working")
            scanned = int(info.get("scanned_rows", 0))
            stored = int(info.get("stored_rows", 0))
            self.root.after(
                0,
                lambda: self.status_var.set(
                    f"CLINVAR ({stage}): scanned {scanned:,} rows, indexed {stored:,} variants..."
                ),
            )

        def _worker() -> None:
            try:
                status = build_clinvar_db(
                    db_path=self.write_db_path,
                    source=self.clinvar_source,
                    progress_cb=_cb,
                )
            except Exception as exc:
                self.root.after(0, lambda: self._on_clinvar_error(str(exc)))
                return
            self.root.after(0, lambda: self._on_clinvar_done(status))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_clinvar_error(self, message: str) -> None:
        self.clinvar_btn.configure(state=tk.NORMAL)
        self.status_var.set(f"CLINVAR ERROR: {message}")
        messagebox.showerror("ClinVar Update Failed", message)

    def _on_clinvar_done(self, status: Dict[str, Any]) -> None:
        self.clinvar_btn.configure(state=tk.NORMAL)
        self.clinvar_var.set(format_clinvar_summary(status))
        self.status_var.set("CLINVAR dual-assembly (GRCh37 + GRCh38) index ready.")
        if self.last_input_path is not None and self.last_input_path.exists():
            self._run_analysis(self.last_input_path)


def launch_gui(
    *,
    snps_path: Path = DEFAULT_SNPS_PATH,
    clinvar_db_path: Optional[Path] = None,
    clinvar_source: str = CLINVAR_URL,
) -> int:
    """Launch the native desktop tkinter GUI."""
    if not _TK_AVAILABLE:
        raise RuntimeError(
            "tkinter is not available in this Python build. Use CLI mode (`dna_analyzer.py <file>`) "
            "or browser fallback (`dna_analyzer.py --serve`)."
        )
    root = tk.Tk()
    DNAAnalyzerApp(
        root,
        snps_path=snps_path,
        clinvar_db_path=clinvar_db_path,
        clinvar_source=clinvar_source,
    )
    root.mainloop()
    return 0
