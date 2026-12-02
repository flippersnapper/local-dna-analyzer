from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from analyzer.clinvar import (
    DEFAULT_CLINVAR_DB,
    get_clinvar_positions,
    get_clinvar_rsids,
    get_clinvar_status,
    lookup_clinvar_by_rsids,
    match_clinvar_variants,
)
from analyzer.parser import (
    CalledVariant,
    ScanResult,
    scan_dna_bytes,
    scan_dna_file,
    scan_dna_stream,
)
from analyzer.paths import get_resource_path

DEFAULT_SNPS_PATH = get_resource_path("data/snps.json")

PHARMACOGENOMICS_LIMITATIONS = (
    "Pharmacogenomics Scope & Phase Warning: Consumer SNP arrays cannot resolve haplotype phase "
    "(whether two variants sit on the same chromosome copy [cis] or opposite copies [trans] across "
    "genes like CYP2C19 or CYP2C9), do not test all rare star alleles, and cannot detect "
    "structural gene deletions or duplications such as CYP2D6 copy-number variants (relevant to "
    "codeine, tramadol, tamoxifen, and many psychiatric drugs). Confirm with a certified clinical "
    "pharmacogenomics test before making prescribing decisions."
)

CATEGORY_ORDER = (
    "Food, Nutrition & Taste",
    "Caffeine & Alcohol",
    "Health & Disease Risk",
    "Pharmacogenomics",
    "ClinVar Clinical Findings",
)

DISCLAIMER_TEXT = (
    "Important Limitation & Medical Disclaimer: Direct-to-consumer DNA microarrays "
    "(including MyHeritage GRCh37/build 37 raw files) rely on targeted chip hybridization, "
    "which has a nonzero genotyping error rate—especially for rare clinical variants and "
    "indels (I/D)—and cannot detect most rare sequencing mutations, structural variants "
    "(large deletions, duplications, rearrangements), or somatic/organ-specific mutations. "
    "This report is strictly informational and educational; never start, stop, or alter "
    "medications or clinical care without confirmatory testing in a certified clinical laboratory."
)

_APOE_DIPLOTYPES: Dict[Tuple[str, str], Tuple[str, str, str, str]] = {
    ("TT", "TT"): (
        "APOE e2/e2",
        "moderate",
        "Homozygous APOE e2/e2 (rs429358 TT + rs7412 TT). Typically associated with lower "
        "LDL cholesterol and lower Alzheimer's disease risk, though ~1-5% of e2/e2 carriers "
        "may develop Type III hyperlipoproteinemia (remnant hyperlipidemia) alongside secondary factors.",
        "Your genes usually keep 'bad' LDL cholesterol low, though refined sugar, white carbs, "
        "and alcohol can push triglycerides up in a few people—stick to whole foods and check "
        "lipid bloodwork now and then.",
    ),
    ("TT", "CT"): (
        "APOE e2/e3",
        "typical",
        "APOE e2/e3 (rs429358 TT + rs7412 CT). Associated with modestly lower average LDL "
        "cholesterol and lower late-onset Alzheimer's disease risk relative to e3/e3.",
        "Favorable cholesterol profile overall—standard healthy meals (whole foods, fish, "
        "vegetables, olive oil) and regular movement suit your APOE type well.",
    ),
    ("TT", "CC"): (
        "APOE e3/e3",
        "typical",
        "APOE e3/e3 (rs429358 TT + rs7412 CC). Most common neutral reference APOE isoform.",
        "Most common APOE type with neutral fat and brain-aging genetics—balanced everyday "
        "healthy eating and exercise apply.",
    ),
    ("CT", "CT"): (
        "APOE e2/e4 (unphased)",
        "notable",
        "Unphased genotype (rs429358 CT + rs7412 CT) most commonly corresponds to APOE e2/e4 "
        "(very rarely e1/e3). Carrying one e4 allele modestly increases statistical risk (~2x) "
        "compared to e3/e3, partially offset by e2; non-deterministic.",
        "You likely carry one APOE4 copy partially balanced by APOE2. Favor olive oil, fatty "
        "fish (salmon/sardines), lean meats, leafy greens, and berries over heavy butter, fried "
        "foods, and sugary snacks, plus stay active and prioritize sleep.",
    ),
    ("CT", "CC"): (
        "APOE e3/e4",
        "notable",
        "APOE e3/e4 (rs429358 CT + rs7412 CC). One copy of the e4 allele; associated with "
        "higher LDL cholesterol sensitivity to saturated fat and ~2-3x relative odds of "
        "late-onset Alzheimer's disease compared with e3/e3 (not deterministic).",
        "Carrying one APOE4 copy means saturated fat (heavy butter, fatty processed meats, fried "
        "foods) and sugar raise 'bad' LDL cholesterol more sharply. Lean toward olive oil, "
        "salmon/sardines, lean meats, colorful veggies, quality sleep, and regular cardio + strength exercise.",
    ),
    ("CC", "CC"): (
        "APOE e4/e4",
        "notable",
        "APOE e4/e4 (rs429358 CC + rs7412 CC). Two copies of the e4 allele; associated with "
        "elevated LDL cholesterol and ~8-12x statistical susceptibility to late-onset "
        "Alzheimer's disease compared with e3/e3 (a statistical risk factor, not a diagnosis).",
        "Two APOE4 copies make heart- and brain-protective habits extra impactful: replace heavy "
        "butter, fatty processed meats, fried foods, and refined sugar with olive oil, fatty fish, "
        "lean meats, leafy greens, berries, solid sleep, and daily exercise.",
    ),
}


def load_curated_snps(snps_path: Path = DEFAULT_SNPS_PATH) -> Dict[str, Any]:
    """Load and return the curated GRCh37 `+` strand knowledge base."""
    text = Path(snps_path).read_text(encoding="utf-8")
    return json.loads(text)


def _snp_links(rsid: str, variation_id: Optional[int]) -> Dict[str, str]:
    rs_digits = rsid[2:] if rsid.startswith("rs") else rsid
    clinvar_url = (
        f"https://www.ncbi.nlm.nih.gov/clinvar/variation/{variation_id}/"
        if variation_id
        else f"https://www.ncbi.nlm.nih.gov/clinvar/?term={rsid}"
    )
    return {
        "snpedia_url": f"https://www.snpedia.com/index.php/Rs{rs_digits}",
        "dbsnp_url": f"https://www.ncbi.nlm.nih.gov/snp/{rsid}",
        "clinvar_url": clinvar_url,
        "pubmed_url": f"https://pubmed.ncbi.nlm.nih.gov/?term={rsid}",
        "gwas_url": f"https://www.ebi.ac.uk/gwas/variants/{rsid}",
    }


def _resolve_haplotype_summaries(
    matched_calls: Dict[str, CalledVariant],
) -> List[Dict[str, Any]]:
    """Derive multi-SNP composite summaries (APOE, HFE, Celiac HLA, TAS2R38)."""
    summaries: List[Dict[str, Any]] = []

    # 1. APOE isoform
    c429 = matched_calls.get("rs429358")
    c7412 = matched_calls.get("rs7412")
    if c429 or c7412:
        if c429 and c7412:
            key = (c429.normalized_result, c7412.normalized_result)
            isoform, impact, text, everyday = _APOE_DIPLOTYPES.get(
                key,
                (
                    "Rare / Atypical APOE Combination",
                    "moderate",
                    f"Unusual unphased combination rs429358={c429.raw_result} and "
                    f"rs7412={c7412.raw_result} (may involve rare e1 allele or array miscall).",
                    "Your APOE markers formed a rare combination—if curious about cholesterol "
                    "response, ask a doctor for a standard lipid panel.",
                ),
            )
            summaries.append(
                {
                    "id": "apoe",
                    "title": "APOE Isoform Diplotype",
                    "rsids": ["rs429358", "rs7412"],
                    "genotypes": f"rs429358: {c429.raw_result} | rs7412: {c7412.raw_result}",
                    "result": isoform,
                    "impact": impact,
                    "summary": text,
                    "everyday_takeaway": everyday,
                }
            )
        else:
            missing = "rs7412" if c429 else "rs429358"
            present = c429 or c7412
            summaries.append(
                {
                    "id": "apoe",
                    "title": "APOE Isoform Diplotype (Partial)",
                    "rsids": ["rs429358", "rs7412"],
                    "genotypes": f"{present.rsid}: {present.raw_result} | {missing}: no-call/absent",
                    "result": "Incomplete APOE Call",
                    "impact": "typical",
                    "summary": f"Both rs429358 and rs7412 must be called to resolve APOE e2/e3/e4 status ({missing} missing).",
                    "everyday_takeaway": f"One of the two APOE spots ({missing}) could not be read from your file, so your full APOE type cannot be determined here.",
                }
            )

    # 2. HFE iron status
    c282 = matched_calls.get("rs1800562")
    h63 = matched_calls.get("rs1799945")
    if c282 and h63:
        g282 = c282.normalized_result
        g63 = h63.normalized_result
        if g282 == "AA":
            hfe_res = "Homozygous HFE C282Y"
            hfe_imp = "notable"
            hfe_txt = "Primary hereditary hemochromatosis risk genotype; clinical iron/ferritin monitoring is often recommended."
            hfe_ev = "Your gut absorbs too much iron from food. Skip iron pills/multivitamins with iron, go easy on heavy red meat and liver until a doctor checks blood ferritin, and ask if regular blood donation helps."
        elif g282 == "AG" and g63 in ("CG", "GG"):
            hfe_res = "Compound Carrier (C282Y + H63D)"
            hfe_imp = "notable"
            hfe_txt = "Carries both HFE C282Y and H63D alleles; modestly increases susceptibility to elevated iron stores compared with single-variant carriers."
            hfe_ev = "Because you carry both iron-absorption markers, your body can absorb more iron than average—avoid unnecessary iron supplements, enjoy red meat in moderate portions rather than huge daily servings, and ask for an occasional iron/ferritin blood check."
        elif g282 == "AG":
            hfe_res = "Single HFE C282Y Carrier"
            hfe_imp = "moderate"
            hfe_txt = "One C282Y allele without H63D; carrier status rarely causes clinical iron overload alone."
            hfe_ev = "Carrying one copy rarely causes iron overload—red meat in normal amounts is usually fine, just skip iron pills unless a blood test proves you are low."
        elif g63 == "GG":
            hfe_res = "Homozygous HFE H63D"
            hfe_imp = "moderate"
            hfe_txt = "Two H63D alleles without C282Y; mild iron elevation possible, very low clinical penetrance."
            hfe_ev = "You absorb slightly more dietary iron than average—skip iron supplements unless a doctor confirms low iron, while normal meals including moderate red meat are generally fine."
        else:
            hfe_res = "No Elevated HFE Iron-Overload Pattern"
            hfe_imp = "typical"
            hfe_txt = "Neither C282Y homozygosity nor C282Y/H63D compound heterozygosity detected."
            hfe_ev = "Normal genetic iron handling—eating red meat, steak, or spinach in normal amounts won't cause genetic iron overload."

        summaries.append(
            {
                "id": "hfe",
                "title": "HFE Iron Absorption Profile",
                "rsids": ["rs1800562", "rs1799945"],
                "genotypes": f"rs1800562: {c282.raw_result} | rs1799945: {h63.raw_result}",
                "result": hfe_res,
                "impact": hfe_imp,
                "summary": hfe_txt,
                "everyday_takeaway": hfe_ev,
            }
        )

    # 3. Celiac HLA DQ2.5 / DQ8 tag summary
    dq2 = matched_calls.get("rs2187668")
    dq8 = matched_calls.get("rs7454108")
    if dq2 and dq8:
        t_dq2 = dq2.normalized_result.count("T")
        c_dq8 = dq8.normalized_result.count("C")
        if t_dq2 == 0 and c_dq8 == 0:
            cel_res = "Neither HLA-DQ2.5 Nor HLA-DQ8 Tag Detected"
            cel_imp = "typical"
            cel_txt = "Absence of both common celiac tag alleles makes typical HLA-DQ2.5/DQ8-mediated celiac predisposition unlikely (note: tag SNPs do not replace clinical HLA typing)."
            cel_ev = "You don't carry the main gluten-sensitivity (celiac) gene markers—wheat, bread, and pasta are very unlikely to trigger celiac disease."
        else:
            parts: List[str] = []
            if t_dq2:
                parts.append(f"HLA-DQ2.5 tag ({t_dq2} copy/copies)")
            if c_dq8:
                parts.append(f"HLA-DQ8 tag ({c_dq8} copy/copies)")
            cel_res = " + ".join(parts)
            cel_imp = "notable" if (t_dq2 == 2 or c_dq8 == 2 or (t_dq2 and c_dq8)) else "moderate"
            cel_txt = "Carries celiac-associated HLA tag allele(s). These tags are common in the general population and represent genetic susceptibility rather than a diagnosis."
            cel_ev = "You carry gene markers linked to gluten problems (celiac disease). Most carriers still tolerate wheat fine, so don't cut gluten if you feel well—but if bread, pasta, or beer causes bloating, stomach pain, low iron, or fatigue, ask your doctor for a celiac blood test before going gluten-free."

        summaries.append(
            {
                "id": "celiac_hla",
                "title": "Celiac Disease HLA Tag Summary",
                "rsids": ["rs2187668", "rs7454108"],
                "genotypes": f"rs2187668: {dq2.raw_result} | rs7454108: {dq8.raw_result}",
                "result": cel_res,
                "impact": cel_imp,
                "summary": cel_txt,
                "everyday_takeaway": cel_ev,
            }
        )

    # 4. TAS2R38 Bitter Taste Profile
    t49 = matched_calls.get("rs713598")
    t262 = matched_calls.get("rs1726866")
    if t49 and t262:
        g49 = t49.normalized_result
        g262 = t262.normalized_result
        if g49 == "GG" and g262 == "GG":
            tas_res = "Likely PAV/PAV (Strong Bitter Taster)"
            tas_imp = "notable"
            tas_txt = "Homozygous for taster alleles at both positions; heightened sensitivity to PTC/PROP and bitter brassica vegetables."
            tas_ev = "Bitter greens (kale, broccoli, Brussels sprouts), dark coffee, and grapefruit taste noticeably sharper to you—roasting veggies with olive oil, garlic, salt, or lemon makes them taste much smoother."
        elif g49 == "CC" and g262 == "AA":
            tas_res = "Likely AVI/AVI (Bitter Non-Taster)"
            tas_imp = "typical"
            tas_txt = "Homozygous for non-taster alleles at both positions; significantly reduced bitterness perception for PTC/PROP compounds."
            tas_ev = "Bitter greens like kale, broccoli, and Brussels sprouts taste milder to you, making it easier to eat plenty of cruciferous vegetables."
        elif ("G" in g49) or ("G" in g262):
            tas_res = "Mixed / Intermediate Bitter Taster (e.g., PAV/AVI)"
            tas_imp = "moderate"
            tas_txt = "Carries at least one taster allele; intermediate sensitivity to bitter phytochemicals."
            tas_ev = "You taste bitter greens and dark coffee moderately—most roasted or seasoned vegetables should taste balanced."
        else:
            tas_res = "Atypical TAS2R38 Combination"
            tas_imp = "typical"
            tas_txt = f"Observed combination rs713598={t49.raw_result}, rs1726866={t262.raw_result}."
            tas_ev = "Bitter sensitivity depends on how these taste variants combine—let your own palate guide how you season greens and coffee."

        summaries.append(
            {
                "id": "tas2r38",
                "title": "TAS2R38 Bitter Taste Profile",
                "rsids": ["rs713598", "rs1726866"],
                "genotypes": f"rs713598: {t49.raw_result} | rs1726866: {t262.raw_result}",
                "result": tas_res,
                "impact": tas_imp,
                "summary": tas_txt,
                "everyday_takeaway": tas_ev,
            }
        )

    # 5. Unphased CYP2C19 Star-Allele Profile (rs4244285 *2 + rs12248560 *17)
    c2c19_2 = matched_calls.get("rs4244285")
    c2c19_17 = matched_calls.get("rs12248560")
    if c2c19_2 and c2c19_17:
        g2 = c2c19_2.normalized_result
        g17 = c2c19_17.normalized_result
        if g2 == "AG" and g17 == "CT":
            c19_res = "Unphased CYP2C19 *2 / *17 (cis/trans Phase Unknown)"
            c19_imp = "notable"
            c19_txt = (
                "Both *2 (loss-of-function) and *17 (increased-function) variants are heterozygous. "
                "Unphased consumer arrays cannot determine whether they lie on opposite chromosomes "
                "(trans, *2/*17 intermediate metabolizer) or the same chromosome (cis). Clinical "
                "phased testing is required before prescribing decisions."
            )
            c19_ev = (
                "You carry two opposing CYP2C19 medication-processing markers (*2 and *17), and home "
                "DNA tests cannot tell whether they sit on the same or opposite chromosome copies. "
                "Share this with a doctor for a clinical lab test before relying on it for Plavix, "
                "omeprazole, or antidepressants."
            )
        elif g2 == "AA":
            c19_res = "Likely CYP2C19 *2/*2 (Poor Metabolizer)"
            c19_imp = "notable"
            c19_txt = "Homozygous *2 loss-of-function; markedly reduced clopidogrel activation and slower PPI/SSRI clearance."
            c19_ev = "Your liver barely activates Plavix (clopidogrel) and clears some reflux and SSRI pills slowly—confirm clinically with your doctor."
        elif g2 == "AG":
            c19_res = "Likely CYP2C19 *1/*2 (Intermediate Metabolizer)"
            c19_imp = "notable"
            c19_txt = "One *2 loss-of-function copy (note: rare star alleles like *3 are not tested here)."
            c19_ev = "Reduced Plavix activation and slower clearance of some reflux/SSRI drugs—verify with a clinical test before medication changes."
        elif g17 == "TT":
            c19_res = "Likely CYP2C19 *17/*17 (Ultrarapid Metabolizer)"
            c19_imp = "notable"
            c19_txt = "Homozygous *17 promoter variant (rare loss-of-function alleles outside *2 not excluded)."
            c19_ev = "Clears omeprazole and several antidepressants very quickly—mention to your doctor."
        elif g17 == "CT":
            c19_res = "Likely CYP2C19 *1/*17 (Rapid Metabolizer)"
            c19_imp = "moderate"
            c19_txt = "One *17 increased-transcription allele without *2."
            c19_ev = "Clears reflux pills (omeprazole) and some SSRIs slightly faster than average."
        else:
            c19_res = "No *2 or *17 Detected (Incomplete Star-Allele Panel)"
            c19_imp = "typical"
            c19_txt = "Neither *2 nor *17 detected; note consumer arrays do not cover all rare CYP2C19 alleles (*3-*8) or copy-number genes like CYP2D6."
            c19_ev = "Neither common CYP2C19 variant was detected (home chips don't cover every rare drug-gene marker)."

        summaries.append(
            {
                "id": "cyp2c19_phase",
                "title": "CYP2C19 Drug Profile (Unphased)",
                "rsids": ["rs4244285", "rs12248560"],
                "genotypes": f"rs4244285 (*2): {c2c19_2.raw_result} | rs12248560 (*17): {c2c19_17.raw_result}",
                "result": c19_res,
                "impact": c19_imp,
                "summary": c19_txt,
                "everyday_takeaway": c19_ev,
            }
        )

    # 6. Unphased CYP2C9 Star-Allele Profile (rs1799853 *2 + rs1057910 *3)
    c2c9_2 = matched_calls.get("rs1799853")
    c2c9_3 = matched_calls.get("rs1057910")
    if c2c9_2 and c2c9_3:
        g9_2 = c2c9_2.normalized_result
        g9_3 = c2c9_3.normalized_result
        if g9_2 == "CT" and g9_3 == "AC":
            c9_res = "Unphased CYP2C9 *2 / *3 (cis/trans Phase Unknown)"
            c9_imp = "notable"
            c9_txt = (
                "Both *2 and *3 reduced-function alleles are heterozygous. Consumer arrays cannot "
                "phase cis vs. trans, though *2/*3 (trans) substantially reduces clearance of "
                "warfarin, phenytoin, and NSAIDs. Clinical pharmacogenomic testing is advised."
            )
            c9_ev = (
                "You carry both CYP2C9*2 and CYP2C9*3 variants (home chips cannot confirm phasing). "
                "Together they can make warfarin, phenytoin, and NSAIDs like ibuprofen clear much slower—"
                "confirm with a clinical lab test before relying on this for dosing."
            )
        elif g9_2 == "TT" or g9_3 == "CC" or (g9_2 == "TT" and g9_3 != "AA") or (g9_3 == "CC" and g9_2 != "CC"):
            c9_res = "Reduced / Poor CYP2C9 Activity (*2/*2 or *3/*3)"
            c9_imp = "notable"
            c9_txt = "Homozygous reduced-function variant; slower clearance of warfarin, phenytoin, and CYP2C9-cleared NSAIDs."
            c9_ev = "Significantly slower breakdown of warfarin and NSAID pain relievers (like ibuprofen)—tell your doctor and verify clinically."
        elif g9_2 == "CT" or g9_3 == "AC":
            c9_res = "Decreased CYP2C9 Activity (*1/*2 or *1/*3)"
            c9_imp = "notable" if g9_3 == "AC" else "moderate"
            c9_txt = "Single reduced-function CYP2C9 allele (*2 or *3); note rare CYP2C9 variants are not tested."
            c9_ev = "Clears warfarin and NSAID pain relievers (like ibuprofen) slower than average—use lowest helpful NSAID doses and tell your doctor before warfarin."
        else:
            c9_res = "No *2 or *3 Detected (Incomplete Star-Allele Panel)"
            c9_imp = "typical"
            c9_txt = "Neither *2 nor *3 detected; rare CYP2C9 star alleles and non-array structural variants (e.g., CYP2D6 CNVs) are not excluded."
            c9_ev = "Neither common CYP2C9 variant was detected (home chips don't cover every rare drug-gene marker)."

        summaries.append(
            {
                "id": "cyp2c9_phase",
                "title": "CYP2C9 Drug Profile (Unphased)",
                "rsids": ["rs1799853", "rs1057910"],
                "genotypes": f"rs1799853 (*2): {c2c9_2.raw_result} | rs1057910 (*3): {c2c9_3.raw_result}",
                "result": c9_res,
                "impact": c9_imp,
                "summary": c9_txt,
                "everyday_takeaway": c9_ev,
            }
        )

    return summaries


def _card_impact(items: List[Dict[str, str]]) -> str:
    if any(it["impact"] == "notable" for it in items):
        return "notable"
    if any(it["impact"] == "moderate" for it in items):
        return "moderate"
    return "typical"


def _build_everyday_overview(
    matches: List[Dict[str, Any]],
    haplotypes: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Build 4 plain-English non-professional summary cards at the top of the report."""
    hap_by_id = {h["id"]: h for h in haplotypes}

    # 1. Diet & Nutrition
    diet_items: List[Dict[str, str]] = []
    skip_food_rsids: Set[str] = set()
    for hid, topic in (
        ("celiac_hla", "Gluten & Wheat"),
        ("hfe", "Red Meat & Iron"),
        ("tas2r38", "Bitter Greens & Taste"),
    ):
        hap = hap_by_id.get(hid)
        if hap is not None:
            skip_food_rsids.update(hap.get("rsids", ()))
            if hap["impact"] in ("notable", "moderate"):
                diet_items.append(
                    {
                        "topic": topic,
                        "text": hap["everyday_takeaway"],
                        "impact": hap["impact"],
                    }
                )

    for m in matches:
        rsid = m["rsid"]
        if rsid in skip_food_rsids or m["impact"] not in ("notable", "moderate"):
            continue
        if m["category"] == "Food, Nutrition & Taste":
            diet_items.append(
                {
                    "topic": m["trait"].split("(", 1)[0].strip(),
                    "text": m["everyday_takeaway"],
                    "impact": m["impact"],
                }
            )
        elif rsid in ("rs7903146", "rs9939609"):
            topic = "Sugar & Refined Carbs" if rsid == "rs7903146" else "Appetite & Protein Satiety"
            diet_items.append(
                {
                    "topic": topic,
                    "text": m["everyday_takeaway"],
                    "impact": m["impact"],
                }
            )

    apoe_hap = hap_by_id.get("apoe")
    if apoe_hap is not None and apoe_hap["impact"] in ("notable", "moderate"):
        diet_items.append(
            {
                "topic": "Fats, Oils & Fish (APOE)",
                "text": apoe_hap["everyday_takeaway"],
                "impact": apoe_hap["impact"],
            }
        )

    if not diet_items:
        diet_items.append(
            {
                "topic": "Overall Food & Nutrition",
                "text": "Your tested markers for dairy/lactose, gluten, iron, and key vitamins look typical—a balanced whole-food diet works well.",
                "impact": "typical",
            }
        )

    # 2. Coffee & Alcohol
    ca_items: List[Dict[str, str]] = [
        {
            "topic": m["trait"].split("(", 1)[0].strip(),
            "text": m["everyday_takeaway"],
            "impact": m["impact"],
        }
        for m in matches
        if m["category"] == "Caffeine & Alcohol" and m["impact"] in ("notable", "moderate")
    ]
    if not ca_items:
        ca_items.append(
            {
                "topic": "Caffeine & Alcohol Processing",
                "text": "Your tested coffee and alcohol breakdown genes look standard—normal moderation applies.",
                "impact": "typical",
            }
        )

    # 3. Health & Daily Habits
    health_items: List[Dict[str, str]] = []
    skip_health_rsids: Set[str] = set()
    if apoe_hap is not None:
        skip_health_rsids.update(apoe_hap.get("rsids", ()))
        if apoe_hap["impact"] in ("notable", "moderate"):
            health_items.append(
                {
                    "topic": f"Brain & Cholesterol ({apoe_hap['result']})",
                    "text": apoe_hap["everyday_takeaway"],
                    "impact": apoe_hap["impact"],
                }
            )

    for m in matches:
        if (
            m["category"] == "Health & Disease Risk"
            and m["rsid"] not in skip_health_rsids
            and m["impact"] in ("notable", "moderate")
        ):
            health_items.append(
                {
                    "topic": m["trait"].split("(", 1)[0].strip(),
                    "text": m["everyday_takeaway"],
                    "impact": m["impact"],
                }
            )

    if not health_items:
        health_items.append(
            {
                "topic": "Everyday Health Markers",
                "text": "None of the tested common health-risk markers stood out—standard healthy sleep, exercise, and regular doctor checkups remain key.",
                "impact": "typical",
            }
        )

    # 4. Medications & Doctor Notes
    med_items: List[Dict[str, str]] = []
    for hid, topic in (
        ("cyp2c19_phase", "CYP2C19 Star-Allele Phase"),
        ("cyp2c9_phase", "CYP2C9 Star-Allele Phase"),
    ):
        hap = hap_by_id.get(hid)
        if hap is not None and hap["impact"] in ("notable", "moderate") and "Unphased" in hap["result"]:
            med_items.append(
                {
                    "topic": topic,
                    "text": hap["everyday_takeaway"],
                    "impact": hap["impact"],
                }
            )

    med_candidates = [
        m
        for m in matches
        if m["category"] in ("Pharmacogenomics", "ClinVar Clinical Findings")
        and m["impact"] in ("notable", "moderate")
    ]
    med_candidates.sort(
        key=lambda m: (
            0 if m["evidence_level"] == "ClinVar Pathogenic" else (1 if m["evidence_level"] == "Well-Established" else 2),
            0 if m["impact"] == "notable" else 1,
        )
    )
    for m in med_candidates[:8]:
        med_items.append(
            {
                "topic": f"{m['gene']} ({m['rsid']})",
                "text": m["everyday_takeaway"],
                "impact": m["impact"],
            }
        )
    if len(med_candidates) > 8:
        extra = len(med_candidates) - 8
        med_items.append(
            {
                "topic": "Additional Results Below",
                "text": f"+ {extra} more medication or ClinVar items are listed in the detailed sections below.",
                "impact": "moderate",
            }
        )
    if not med_items:
        med_items.append(
            {
                "topic": "Medications & Clinical Notes",
                "text": "No flagged medication-sensitivity or clinical variants were found among the tested spots (note: home DNA chips do not cover all medical genes).",
                "impact": "typical",
            }
        )

    return [
        {
            "id": "diet",
            "title": "What to Eat & Watch Out For (Food & Nutrition)",
            "impact": _card_impact(diet_items),
            "items": diet_items,
        },
        {
            "id": "caffeine_alcohol",
            "title": "Coffee & Alcohol",
            "impact": _card_impact(ca_items),
            "items": ca_items,
        },
        {
            "id": "health_habits",
            "title": "Daily Habits & Health Checks",
            "impact": _card_impact(health_items),
            "items": health_items,
        },
        {
            "id": "medications",
            "title": "Medications & Clinical Notes",
            "impact": _card_impact(med_items),
            "items": med_items,
        },
    ]


def build_report(
    scan: ScanResult,
    filename: str = "uploaded_dna.csv",
    snps_path: Path = DEFAULT_SNPS_PATH,
    clinvar_db_path: Path = DEFAULT_CLINVAR_DB,
) -> Dict[str, Any]:
    """Match scanned variants against curated SNPs and optional local ClinVar SQLite DB."""
    curated_data = load_curated_snps(snps_path)
    curated_list = curated_data["snps"]
    clinvar_status = get_clinvar_status(clinvar_db_path)

    matched_calls = scan.matched_calls
    active_assembly = (
        "GRCh38"
        if scan.stats.detected_build == "GRCh38"
        and "GRCh38" in clinvar_status.get("assemblies", [])
        else "GRCh37"
    )
    curated_rsids = [snp["rsid"] for snp in curated_list if snp["rsid"] in matched_calls]
    clinvar_enrichment = (
        lookup_clinvar_by_rsids(clinvar_db_path, curated_rsids, assembly=active_assembly)
        if clinvar_status["installed"]
        else {}
    )

    matches: List[Dict[str, Any]] = []
    curated_matched_rsids: Set[str] = set()

    for snp in curated_list:
        rsid = snp["rsid"]
        call = matched_calls.get(rsid)
        if call is None:
            continue

        curated_matched_rsids.add(rsid)
        gt_info = snp["genotypes"].get(call.normalized_result)
        if gt_info is None:
            gt_info = {
                "impact": "typical",
                "label": f"Unlisted Genotype ({call.normalized_result})",
                "summary": (
                    f"Observed genotype {call.raw_result} is not in the standard biallelic "
                    f"GRCh37 (+) table for {rsid}; check dbSNP/SNPedia for rare alleles or strand notes."
                ),
                "everyday": (
                    f"Your DNA file shows an uncommon letter combination ({call.raw_result}) at "
                    f"this spot that doesn't match the usual patterns—check the reference links below."
                ),
            }

        var_id = snp.get("clinvar_variation_id")
        cv_rows = clinvar_enrichment.get(rsid, [])
        cv_sig = None
        cv_review = None
        cv_stars = None
        if cv_rows:
            best_cv = max(cv_rows, key=lambda r: int(r["review_stars"]))
            cv_sig = best_cv["clinical_significance"]
            cv_review = best_cv["review_status"]
            cv_stars = int(best_cv["review_stars"])
            if not var_id:
                var_id = int(best_cv["variation_id"])

        links = _snp_links(rsid, var_id)
        is_discordant = rsid in scan.discordant_rsids
        everyday_text = gt_info.get("everyday", gt_info["summary"])
        interp_text = gt_info["summary"]
        if is_discordant:
            warn_prefix = (
                "[Duplicate Probe Warning: your DNA file had conflicting calls at this marker] "
            )
            everyday_text = warn_prefix + everyday_text
            interp_text = warn_prefix + interp_text

        default_pos = int(
            snp["position_grch38"]
            if scan.stats.detected_build == "GRCh38" and snp.get("position_grch38")
            else snp["position_grch37"]
        )
        matches.append(
            {
                "rsid": rsid,
                "chromosome": call.chromosome or snp["chromosome"],
                "position": call.position or default_pos,
                "gene": snp["gene"],
                "category": snp["category"],
                "trait": snp["trait"],
                "evidence_level": snp["evidence_level"],
                "impact": gt_info["impact"],
                "raw_result": call.raw_result,
                "normalized_result": call.normalized_result,
                "genotype_label": gt_info["label"],
                "everyday_takeaway": everyday_text,
                "interpretation": interp_text,
                "study_basis": snp.get("study_basis", ""),
                "discordant_probe": is_discordant,
                "source": "Curated",
                "clinvar_significance": cv_sig,
                "clinvar_review_status": cv_review,
                "clinvar_stars": cv_stars,
                "clinvar_variation_id": var_id,
                **links,
            }
        )

    clinvar_matches: List[Dict[str, Any]] = []
    if clinvar_status["installed"]:
        clinvar_matches = match_clinvar_variants(
            clinvar_db_path,
            matched_calls,
            exclude_rsids=curated_matched_rsids,
            discordant_rsids=scan.discordant_rsids,
            assembly=active_assembly,
        )
        matches.extend(clinvar_matches)

    by_category: Dict[str, int] = {cat: 0 for cat in CATEGORY_ORDER}
    by_evidence: Dict[str, int] = {
        "Well-Established": 0,
        "ClinVar Pathogenic": 0,
        "Research Association": 0,
    }
    notable_count = 0
    moderate_count = 0

    for item in matches:
        cat = item["category"]
        by_category[cat] = by_category.get(cat, 0) + 1
        ev = item["evidence_level"]
        by_evidence[ev] = by_evidence.get(ev, 0) + 1
        if item["impact"] == "notable":
            notable_count += 1
        elif item["impact"] == "moderate":
            moderate_count += 1

    haplotypes = _resolve_haplotype_summaries(matched_calls)
    everyday_overview = _build_everyday_overview(matches, haplotypes)
    stats = scan.stats

    build_warning = stats.build_warning
    if stats.detected_build == "GRCh38" and active_assembly == "GRCh38":
        build_warning = None

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "filename": filename,
        "genome_build": stats.detected_build if stats.detected_build in ("GRCh37", "GRCh38") else curated_data.get("genome_build", "GRCh37"),
        "strand": curated_data.get("strand", "+"),
        "disclaimer": DISCLAIMER_TEXT,
        "pharmacogenomics_limitations": PHARMACOGENOMICS_LIMITATIONS,
        "clinvar_status": clinvar_status,
        "stats": {
            "total_rows": stats.total_rows,
            "called_rows": stats.called_rows,
            "no_call_rows": stats.no_call_rows,
            "indel_rows": stats.indel_rows,
            "malformed_rows": stats.malformed_rows,
            "parse_seconds": stats.parse_seconds,
            "build_warning": build_warning,
            "detected_format": stats.detected_format,
            "detected_build": stats.detected_build,
            "active_clinvar_assembly": active_assembly,
            "discordant_duplicates": stats.discordant_duplicates,
            "curated_total": len(curated_list),
            "curated_matched": len(curated_matched_rsids),
            "clinvar_matched": len(clinvar_matches),
            "total_findings": len(matches),
            "notable_count": notable_count,
            "moderate_count": moderate_count,
            "by_category": by_category,
            "by_evidence": by_evidence,
        },
        "everyday_overview": everyday_overview,
        "haplotype_summaries": haplotypes,
        "matches": matches,
    }


def _collect_targets(
    snps_path: Path,
    clinvar_db_path: Path,
    include_clinvar_positions: bool = False,
) -> Tuple[Set[str], Dict[Tuple[str, int], str]]:
    curated = load_curated_snps(snps_path)
    targets: Set[str] = set()
    positions: Dict[Tuple[str, int], str] = {}

    if include_clinvar_positions and Path(clinvar_db_path).exists():
        status = get_clinvar_status(clinvar_db_path)
        for asm in status.get("assemblies", ["GRCh37"]):
            positions.update(get_clinvar_positions(clinvar_db_path, assembly=asm))

    for snp in curated["snps"]:
        rsid = snp["rsid"]
        chrom = str(snp["chromosome"])
        targets.add(rsid)
        positions[(chrom, int(snp["position_grch37"]))] = rsid
        if snp.get("position_grch38"):
            positions[(chrom, int(snp["position_grch38"]))] = rsid

    if Path(clinvar_db_path).exists():
        targets |= get_clinvar_rsids(clinvar_db_path)
    return targets, positions


def _collect_target_rsids(
    snps_path: Path,
    clinvar_db_path: Path,
) -> Set[str]:
    targets, _positions = _collect_targets(snps_path, clinvar_db_path)
    return targets


def analyze_stream(
    lines: Iterable[str],
    filename: str = "uploaded_dna.csv",
    snps_path: Path = DEFAULT_SNPS_PATH,
    clinvar_db_path: Path = DEFAULT_CLINVAR_DB,
) -> Dict[str, Any]:
    """Stream-analyze a consumer raw DNA line stream."""
    is_vcf = ".vcf" in filename.lower()
    targets, positions = _collect_targets(
        snps_path, clinvar_db_path, include_clinvar_positions=is_vcf
    )
    scan = scan_dna_stream(lines, target_rsids=targets, target_positions=positions)
    return build_report(
        scan,
        filename=filename,
        snps_path=snps_path,
        clinvar_db_path=clinvar_db_path,
    )


def analyze_bytes(
    raw_bytes: bytes,
    filename: str = "uploaded_dna.zip",
    snps_path: Path = DEFAULT_SNPS_PATH,
    clinvar_db_path: Path = DEFAULT_CLINVAR_DB,
) -> Dict[str, Any]:
    """Analyze in-memory plain, `.gz`, or `.zip` DNA file bytes."""
    low = filename.lower()
    is_vcf_or_zip = ".vcf" in low or low.endswith(".zip")
    targets, positions = _collect_targets(
        snps_path, clinvar_db_path, include_clinvar_positions=is_vcf_or_zip
    )
    scan = scan_dna_bytes(
        raw_bytes,
        filename=filename,
        target_rsids=targets,
        target_positions=positions,
    )
    return build_report(
        scan,
        filename=filename,
        snps_path=snps_path,
        clinvar_db_path=clinvar_db_path,
    )


def analyze_file(
    input_path: Path,
    snps_path: Path = DEFAULT_SNPS_PATH,
    clinvar_db_path: Path = DEFAULT_CLINVAR_DB,
) -> Dict[str, Any]:
    """Stream-analyze a local DNA file (`.txt`, `.csv`, `.tsv`, `.vcf`, `.gz`, `.zip`)."""
    path = Path(input_path)
    low = path.name.lower()
    is_vcf_or_zip = ".vcf" in low or low.endswith(".zip")
    targets, positions = _collect_targets(
        snps_path, clinvar_db_path, include_clinvar_positions=is_vcf_or_zip
    )
    scan = scan_dna_file(path, target_rsids=targets, target_positions=positions)
    return build_report(
        scan,
        filename=path.name,
        snps_path=snps_path,
        clinvar_db_path=clinvar_db_path,
    )
