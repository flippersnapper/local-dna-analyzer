# Local Privacy-First DNA Analyzer

A 100% local, zero-dependency Python app & standalone Windows `.exe` that analyzes consumer raw DNA exports completely on your own computer—turning raw genetic letters into a searchable desktop UI or offline HTML report with plain-English takeaways for non-professionals alongside peer-reviewed technical references.

- **Instant Desktop App (`LocalDNAAnalyzer.exe`)** — double-click to start, zero Python install or terminal needed
- **Zero open ports, zero uploads, zero tracking** — runs natively offline on your own machine
- **Zero runtime dependencies** (100% Python 3.9+ standard library—easy to audit inside `src/`)
- **Universal provider support** (MyHeritage, 23andMe, AncestryDNA, FamilyTreeDNA, LivingDNA, VCF, and direct `.zip`/`.gz` archives) with **dual-assembly `GRCh37` + `GRCh38` ClinVar** support

![Local Privacy-First DNA Analyzer — Plain-English Food & Nutrition Guide](.github/assets/desktop-food-guide.jpg)
*100% offline desktop terminal running on synthetic [sample_myheritage.csv](src/tests/sample_myheritage.csv) data — zero uploads, zero open ports.*

---

## Instant Start (No IT Skills Needed — Windows)

You do **not** need Python, coding tools, or the command line:

- **Option A — Releases (1-click download):** Download `LocalDNAAnalyzer.exe` from the **Releases** sidebar on the right and double-click it.
- **Option B — Repository ZIP:** Click **Code -> Download ZIP**, extract the folder, and double-click **`LocalDNAAnalyzer.exe`** right at the top of the folder.

### Using the App in 3 Clicks
1. Click **`> OPEN DNA FILE...`** and select your DNA file (you can pick your provider's original `.zip` download directly—no need to unzip it onto disk) or click **`LOAD SAMPLE`** to test with synthetic data.
2. Read your **`Plain-English Guide`**, **`Multi-SNP & Drug Profiles`**, and **`All Markers`** tabs inside the desktop window.
3. Optional: Click **`UPDATE CLINVAR DB`** to download public NCBI ClinVar clinical variants locally, or click **`SAVE HTML REPORT...`** to export a standalone offline report (`connect-src 'none'`).

> **Note about Windows SmartScreen:** Because `LocalDNAAnalyzer.exe` is an unsigned open-source binary, Windows Defender SmartScreen may show *"Windows protected your PC"*. Click **More info -> Run anyway**—or audit the source in `src/` and build the `.exe` yourself using the steps below.

---

## More Screenshots (Synthetic Sample Data)

![Local Privacy-First DNA Analyzer — Coffee, Alcohol & Daily Health Checks](.github/assets/desktop-health-guide.jpg)

Want to see what the exported standalone report looks like? [View Full Exported Offline HTML Report Preview (PDF)](.github/assets/sample-report-preview.pdf) *(generated from synthetic sample data; exported `.html` reports enforce `connect-src 'none'`)*.

---

## Supported DNA File Formats

| Provider / Format | Typical Filename | Syntax Auto-Detected |
| :--- | :--- | :--- |
| **MyHeritage / FamilyTreeDNA** | `.csv`, `.txt`, `.zip` | Quoted or unquoted 4-column CSV (`RSID,CHROMOSOME,POSITION,RESULT`) |
| **23andMe** | `.txt`, `.zip` | 4-column TSV (`# rsid\tchromosome\tposition\tgenotype`) |
| **AncestryDNA** | `.txt`, `.zip` | 5-column split-allele TSV (`rsid\tchromosome\tposition\tallele1\tallele2`) |
| **LivingDNA / TellmeGen / Other** | `.csv`, `.tsv`, `.txt`, `.zip` | Standard 4-column or 5-column TSV/CSV exports |
| **Whole-Genome / Exome VCF** | `.vcf`, `.vcf.gz` | VCF (`#CHROM\tPOS\tID\tREF\tALT...`), including `ID == "."` GRCh37/GRCh38 coordinate matching & indels |

**Automatic Genome Build Detection:** Checks both `#` header metadata and landmark SNP coordinates to identify `GRCh37` vs. `GRCh38` automatically.

---

## Running or Building from Source (Optional)

### 1. Launch Desktop GUI from Source
```bash
python src/dna_analyzer.py
```

### 2. Standalone CLI HTML Report Generator
```bash
python src/dna_analyzer.py path/to/your_dna_download.zip -o C:\local\report.html
```
Streams ~600,000+ rows in under 2 seconds and outputs a single self-contained, searchable `report.html` (`Content-Security-Policy: connect-src 'none'`). Warns if the destination is inside a cloud-synced folder (OneDrive, Dropbox, Google Drive, iCloud).

### 3. Optional Browser Localhost Mode (`--serve`)
```bash
python src/dna_analyzer.py --serve --port 8765
```

### 4. Optional NCBI ClinVar Local Dual-Assembly Index (`--update-db`)
```bash
python src/dna_analyzer.py --update-db
```
Streams NCBI ClinVar's public `variant_summary.txt.gz` directly into your per-user local AppData SQLite index (`%LOCALAPPDATA%\LocalDNAAnalyzer\clinvar.db` on Windows), indexing **both `GRCh37` and `GRCh38`** clinical and drug-response annotations (`Pathogenic`, `Likely pathogenic`, `drug response`, `risk factor`, etc.). You can also update this from the desktop GUI.

### 5. Build Standalone Windows `.exe` Yourself
```bash
pip install pyinstaller
python src/build_exe.py
```
Produces `LocalDNAAnalyzer.exe` directly at the project root (with build cache tucked inside `src/build/`), bundling [src/data/snps.json](src/data/snps.json) and [src/tests/sample_myheritage.csv](src/tests/sample_myheritage.csv). Pushing a `v*` tag to GitHub also builds and attaches `LocalDNAAnalyzer.exe` to a GitHub Release automatically via [build-exe.yml](.github/workflows/build-exe.yml).

---

## How It Works (Empirical Study Comparison)

1. **Local Variant Extraction:** As your file streams line by line, the parser normalizes unordered diploid pairs (`TC` == `CT`), missing/no-calls (`--`, `00`, `./.`, empty), indels (`I`/`D`), and flags discordant duplicate chip probes if the same `rsID` appears twice with conflicting calls.
2. **Strand-Verified & Dual-Build Matching:** Curated variants in [src/data/snps.json](src/data/snps.json) are verified on the **genomic forward (`+`) strand** with both `GRCh37` and `GRCh38` positions (covering reverse-strand genes such as *MTHFR*, *F5*, *CYP2C19*, *CYP2C9*, *VKORC1*, and *OR6A2*).
3. **Comparison Against Published Studies:** Your genotype is compared against peer-reviewed Genome-Wide Association Studies (GWAS), metabolic/enzyme studies, CPIC pharmacogenomics guidelines, and—if enabled—NCBI ClinVar clinical submissions (`>= 2` review stars filter included).
4. **Plain-English Guide (Suggestions Only):**
   - Top-level **Plain-English Guide (For Non-Professionals)** grouped into *What to Eat & Watch Out For*, *Coffee & Alcohol*, *Daily Habits & Health Checks*, and *Medications & Clinical Notes*.
   - **In Plain English** callout on every marker card alongside technical genetics details, empirical study basis, and links to SNPedia, NCBI dbSNP, NCBI ClinVar, PubMed, and the GWAS Catalog.

> **Suggestions Only — Not Medical Advice:** All dietary, lifestyle, and medication interpretations are **educational suggestions** derived from statistical population studies—not diagnoses, meal prescriptions, or clinical directives. Many GWAS studies were conducted primarily in European or East Asian cohorts, and effect sizes vary across ancestries.

---

## DNA Privacy & Safety Guide

- **Zero Server / Zero Uploads:** Default desktop mode opens zero network ports; exported HTML reports enforce `connect-src 'none'`.
- **No Unpacked Plaintext Needed:** Open your provider's original `.zip` or `.gz` archive directly.
- **Cloud-Sync & OS Trace Protection:** Both the GUI and CLI warn you if you try saving a report into OneDrive, Dropbox, Google Drive, or iCloud Drive, and temporary browser previews are auto-deleted on exit.
- **Clean Git Hygiene:** `clinvar.db` lives in per-user AppData (not the repo), and `.gitignore` excludes `*.db`, `*.csv`, `*.txt`, `*.vcf`, `*.zip`, and `*_report.html`. Verify `git status` before pushing any fork.
- **Policies:** See our [Security & Privacy Policy](.github/SECURITY.md) and [Contributing Guide](.github/CONTRIBUTING.md).

---

## Important Genotyping & Pharmacogenomics Disclaimer
Direct-to-consumer SNP microarrays have nonzero genotyping/miscall error rates—especially for rare ClinVar pathogenic positions and indels (`I`/`D`)—and **cannot detect most rare sequencing variants, large structural variants (CNVs/rearrangements), haplotype phase (`cis` vs. `trans` across compound variants like `CYP2C19 *2/*17` or `CYP2C9 *2/*3`), or gene copy-number variants such as `CYP2D6`**. Always verify any clinically relevant finding through a certified clinical laboratory before making medical or medication decisions.

---

## Running Tests
```bash
python -m unittest discover -s src/tests -t src -v
```
Covers MyHeritage CSV, 23andMe TSV, AncestryDNA 5-column TSV, GRCh37 & GRCh38 VCF (`.vcf` & `.vcf.gz`), `.zip` extraction & zip-bomb cap, GRCh38 build auto-detection, discordant duplicate probes, unphased `CYP2C19`/`CYP2C9` star-allele warnings, legacy v1 + dual-assembly v2 ClinVar SQLite matching, cloud-sync path detection, a 600,000-row `< 2.0s` benchmark, XSS escaping, and `--serve` `Host`/`Origin` hardening using synthetic data ([src/tests/sample_myheritage.csv](src/tests/sample_myheritage.csv)).

## License
[MIT](LICENSE)
