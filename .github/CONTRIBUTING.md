# Contributing

Thank you for helping improve this local, privacy-first DNA analyzer!

## Core Ground Rules
1. **Zero External Dependencies:** Keep the runtime 100% Python standard library (`>= 3.9`) so anyone can inspect and run it safely offline.
2. **Never Commit Real DNA Data:** Never include real human genotype exports or personal reports in commits, tests, fixtures, or issues. All test fixtures must be synthetic.
3. **Keep Output Educational & Non-Alarmist:** Plain-English notes (`"everyday"`) must clearly communicate that markers reflect statistical research or carrier status—never diagnoses or medical directives.

## Checklist for Adding or Editing Curated SNPs (`src/data/snps.json`)
Every SNP entry in `src/data/snps.json` must satisfy all of the following:
- **Reference Assembly & Strand:** Coordinates (`position_grch37`) and alleles must be verified on **GRCh37 (hg19)**, **genomic forward (`+`) strand**. (Double-check genes on the reverse transcript strand such as `MTHFR`, `F5`, `CYP2C19`, `CYP2C9`, `DPYD`, `VKORC1`, `OR6A2`, `TAS2R38`, `FADS1`, `ADH1B`—many papers report cDNA/coding strand rather than genomic `+` strand!)
- **Canonical Sorted Keys:** Genotype keys in `"genotypes"` must be alphabetically sorted (`"CT"` not `"TC"`, `"AG"` not `"GA"`).
- **Evidence Badge:** `"evidence_level"` must be one of `"Well-Established"`, `"ClinVar Pathogenic"`, or `"Research Association"`.
- **Empirical Citation Basis:** Include `"study_basis"` naming the peer-reviewed GWAS/cohort/CPIC guideline and ancestry/cohort context. Do not invent unverified PubMed IDs.
- **Plain-English Explanation:** Every genotype must include a non-empty `"everyday"` explanation for non-professionals.

## Running Tests Locally
```bash
python -m unittest discover -s src/tests -t src -v
```
All tests (including the 600,000-row `< 2.0s` streaming benchmark) must pass before opening a Pull Request.
