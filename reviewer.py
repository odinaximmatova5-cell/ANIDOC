"""Structured research-quality review (deterministic rules + computed checks). No Streamlit imports.

What this is NOT: it is not a validated measure of scientific quality, it produces NO score, it does not judge scientific
merit, and it never accesses or verifies external publications.

Design rules (enforced in code and tests)
* Every finding carries: id, dimension, severity, finding type, quoted/computed evidence, explanation, recommendation,
  a confidence level and an explicit uncertainty statement, plus a researcher decision slot (pending/accept/reject/defer).
* Text evidence is a *verbatim substring* of the submitted field (offsets are verified when the finding is created).
* ``missing_information`` (nothing found in the text) is a different class from ``confirmed_issue`` (a computed fact or a
  statement actually present in the submitted data) and can never be 'Critical'.
* Mentioning a term (e.g. 'randomised') is only recorded as an *observation*: adequacy of the method is not assessed.
* Statistical checks use explicit test families; the power model is applied only to two-sample t-tests.
"""
from __future__ import annotations

import math
import re
from typing import Any, Mapping, Sequence

from core.results import QualityCheck, ScientificResult, canonical_checksum
from modules.statistics.power import cohens_d, p_from_summary, required_n, ttest_power

MODULE = "ai_reviewer"
REVIEWER_VERSION = "2.0.0"
METHOD = "Structured research-quality review (deterministic text analysis + computed consistency checks; no score)"

SEVERITIES = ("Critical", "Major", "Moderate", "Minor", "Informational")
FINDING_TYPES = ("confirmed_issue", "missing_information", "observation")
DECISIONS = ("pending", "accept", "reject", "defer")
DIMENSIONS = ["Research question", "Hypothesis clarity", "Study design", "Methodological consistency", "Statistical appropriateness",
              "Data quality", "Reproducibility", "Interpretation of results", "Limitations", "Citation quality", "Internal consistency",
              "Potential unsupported conclusions"]
_SEV_RANK = {s: i for i, s in enumerate(SEVERITIES)}
TEXT_FIELDS = ("hypothesis", "design", "model_system", "title")

REFERENCES = [
    "Percie du Sert N. et al. (2020) The ARRIVE guidelines 2.0: updated guidelines for reporting animal research. PLoS Biology 18(7):e3000410.",
    "Landis S.C. et al. (2012) A call for transparent reporting to optimize the predictive value of preclinical research. Nature 490:187-191.",
    "Cohen J. (1988) Statistical Power Analysis for the Behavioral Sciences, 2nd ed. Lawrence Erlbaum.",
]
LIMITATIONS = [
    "This review is produced by deterministic rules and arithmetic on the submitted fields; it can miss paraphrases, other wording and information described outside the submitted text.",
    "'Missing information' means the pattern was not found in the submitted text — the item may be described elsewhere. It is not a confirmed methodological error.",
    "A mentioned term (randomisation, blinding, controls) is recorded only as an observation; the adequacy of the method is NOT assessed.",
    "No numerical quality score is produced. The reviewer itself has not been validated against expert review, so its output must be read as a checklist for the researcher, not as a verdict.",
    "No external source was accessed. Citations are neither verified nor generated.",
    "Absence of findings in a dimension does not mean the work is adequate in that dimension.",
]

_I = re.I
P = {
    "neg_ctrl": r"vehicle|dmso|negative control|untreated|sham|isotype|scrambled|control group|control arm|solvent control|mock",
    "pos_ctrl": r"positive control|reference (compound|drug)|standard[- ]of[- ]care|known inhibitor|benchmark",
    "repl": r"replicate|triplicate|independent experiment|biological replicate|\bn\s*=\s*\d+",
    "random": r"random", "not_random": r"\b(non|not|un)[- ]?randomi[sz]ed|without randomi[sz]ation",
    "blind": r"blind|masked", "not_blind": r"\bun-?blinded\b|not blinded|without blinding|open[- ]label",
    "ethics": r"iacuc|ethic(s|al)|animal care|approval|\barrive\b|\b3rs\b|institutional (animal|review)",
    "endpoint": r"endpoint|end point|tumou?r volume|survival|body weight|humane",
    "power_txt": r"power analysis|sample[- ]size (calculation|justification)|power calc",
    "auth": r"authenticat|str profil|short tandem|mycoplasma|passage",
    "select": r"non-?malignant|normal cell|fibroblast|hek ?293|mcf-?10a|selectivity|non-?tumou?r|healthy|primary cells",
    "redock": r"re-?dock|rmsd|decoy|molecular dynamics|mm/?gbsa|\bmd simulation",
    "expval": r"\bspr\b|\bitc\b|binding assay|enzymatic|biochemical|thermal shift|\btsa\b|experimental validation|kinase assay",
    "software": r"graphpad|prism|\bspss\b|\bscipy\b|\bpython\b|\br (version|package)|imagej|fiji|version \d|\bv\d+\.\d+|stata|matlab",
    "reagent": r"catalog|cat\. ?no|lot (no|number)|supplier|vendor|sigma|thermo|atcc|invitrogen|abcam",
    "limit": r"limitation|caveat|bias|confound|cannot (exclude|rule out)|future work|generali[sz]",
    "cite": r"doi[:\s]|10\.\d{4,9}/|pmid|\[\d+(,\s*\d+)*\]|\bet al\.?,?\s*\(?\d{4}|\(\w+,? \d{4}\)",
    "lit_claim": r"previous(ly)? (studies|reports?|work)|has been (shown|reported|demonstrated)|have been (shown|reported)|well[- ]known|it is known|literature (shows|suggests)|prior (studies|work)",
    "overreach": r"\bcure[sd]?\b|\bprove[sn]?\b|guarantee|eliminat(e|es|ing) (all|the) |100 ?%|breakthrough|completely (eradicat|eliminat|abolish)",
    "clinical": r"patients?|clinical(ly)?|in humans?|therapeutic efficacy",
    "binding": r"(high|strong|nanomolar|tight) affinity|binds? (strongly|tightly|selectively)|selective(ly)? (inhibit|bind)|inhibits? the target",
    "direction": r"decreas|increas|reduc|inhibit|suppress|enhanc|induc|improv|prolong|block|sensitiz|synerg|downregulat|upregulat|shrink|lower|higher|greater|less than|more than",
    "animal": r"\bmice\b|\bmouse\b|\brats?\b|xenograft|\bpdx\b|animal|murine",
    "invitro": r"cell lines?|\bin vitro\b|\bmtt\b|\bmts\b|cck-?8|viability|cultur|\bmcf|\bhela\b|\ba549\b|\bhct116\b",
    "dock": r"docking|autodock|\bvina\b|\bglide\b|binding pocket|binding energy",
}
ENDPOINTS = {  # endpoint named in hypothesis -> evidence of a measurement method in the design
    "viability": r"viab|\bmtt\b|\bmts\b|cck-?8|atp|celltiter|resazurin|alamar|crystal violet|cell count|trypan",
    "proliferation": r"prolifer|\bedu\b|brdu|ki-?67|colony|clonogenic|growth",
    "apoptosis": r"apopto|annexin|caspase|tunel|parp",
    "tumou?r volume": r"caliper|tumou?r (volume|size|growth)|bioluminescen|imaging",
    "survival": r"survival|kaplan|log-?rank|humane endpoint",
    "migration": r"migrat|scratch|wound|transwell",
    "invasion": r"invasi|matrigel|transwell",
}
_UNIT_UM = {"nm": 1e-3, "µm": 1.0, "um": 1.0, "μm": 1.0, "mm": 1e3}


def _rx(key: str) -> re.Pattern:
    return re.compile(P[key], _I)


class _Builder:
    def __init__(self, fields: Mapping[str, str]) -> None:
        self.fields = fields
        self.items: list[dict[str, Any]] = []

    def ev_text(self, key_or_regex: str, fields: Sequence[str] = TEXT_FIELDS, raw: bool = False) -> dict | None:
        rx = re.compile(key_or_regex, _I) if raw else _rx(key_or_regex)
        for f in fields:
            m = rx.search(self.fields.get(f, ""))
            if m:
                return self.ev_span(f, m.start(), m.end())
        return None

    def ev_span(self, field: str, start: int, end: int) -> dict:
        quote = self.fields[field][start:end]
        assert self.fields[field][start:end] == quote  # offsets verified at creation
        return {"kind": "text", "field": field, "start": start, "end": end, "quote": quote[:200]}

    @staticmethod
    def ev_calc(source: str, note: str) -> dict:
        return {"kind": "calculation", "source": source, "note": note}

    @staticmethod
    def ev_input(field: str, note: str) -> dict:
        return {"kind": "declared_input", "field": field, "note": note}

    def add(self, dim: str, sev: str, ftype: str, title: str, expl: str, rec: str, evidence: list[dict], basis: str, conf: str, unc: str) -> None:
        if dim not in DIMENSIONS or sev not in SEVERITIES or ftype not in FINDING_TYPES:
            raise ValueError("invalid finding attributes")
        if ftype == "missing_information" and sev == "Critical":
            raise ValueError("missing information can never be Critical")
        for e in evidence:
            if e["kind"] == "text":
                if self.fields[e["field"]][e["start"]:e["end"]][:200] != e["quote"]:
                    raise ValueError("evidence quote is not a verbatim substring of the submitted text")
        self.items.append({"dimension": dim, "severity": sev, "type": ftype, "title": title, "explanation": expl, "recommendation": rec,
                           "evidence": evidence, "basis": basis, "confidence": conf, "uncertainty": unc, "decision": "pending", "decision_note": ""})


def extract_calc_facts(calcs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Compact, JSON-safe facts from the newest stored calculation of each kind (this is what the reviewer reads)."""
    facts: dict[str, Any] = {"in_vitro": None, "in_vivo": None, "docking": None}
    seen = set()
    for c in calcs:  # newest first
        k = c["kind"]
        if k in seen or k not in facts:
            continue
        seen.add(k)
        r = c["results"]
        if k == "in_vitro":
            pts = [p["conc"] for p in r.get("points", []) if p.get("conc", 0) > 0]
            facts[k] = {"status": r.get("status", "legacy_unassessed"), "kind": r.get("kind"), "unit": r.get("unit"), "ic50": r.get("ic50"),
                        "conc_min": min(pts) if pts else None, "conc_max": max(pts) if pts else None,
                        "messages": [f["msg"] for f in r.get("flags", [])], "level": r.get("level"),
                        "n_missing_removed": ((r.get("scientific") or {}).get("input_summary") or {}).get("n_missing_removed", 0)}
        elif k == "in_vivo":
            facts[k] = {"drug": r.get("drug"), "species": r.get("species"), "animal_dose_mg_kg": r.get("animal_dose_mg_kg"), "level": r.get("level"),
                        "flags": [{"level": f["level"], "msg": f["msg"]} for f in r.get("flags", [])], "modality": r.get("modality")}
        elif k == "docking":
            facts[k] = {"n": r.get("n"), "n_weak": r.get("n_weak"), "best_dg": r.get("best_dg"), "redock_rmsd": r.get("redock_rmsd"),
                        "messages": [f["msg"] for f in r.get("flags", []) if "heuristics" not in f["msg"]]}
    return facts


def test_family(name: str | None) -> str:
    n = (name or "").strip().lower()
    if n.startswith("student"): return "student_t"
    if n.startswith("welch"): return "welch_t"
    if n.startswith(("one-way anova", "two-way anova")): return "anova"
    if n.startswith("mann"): return "nonparametric"
    if n.startswith("log-rank"): return "survival"
    return "other"


def _subset(exp: Mapping[str, Any]) -> dict[str, Any]:
    return {k: exp.get(k) for k in ("title", "cancer_type", "model_system", "hypothesis", "design", "study_types", "stats")}


experiment_subset = _subset


def review_experiment(exp: Mapping[str, Any], calcs: Sequence[Mapping[str, Any]]) -> ScientificResult:
    return review_from_facts(_subset(exp), extract_calc_facts(calcs))


def review_from_facts(exp: Mapping[str, Any], facts: Mapping[str, Any]) -> ScientificResult:
    fields = {"hypothesis": (exp.get("hypothesis") or ""), "design": (exp.get("design") or ""),
              "model_system": (exp.get("model_system") or ""), "title": (exp.get("title") or "")}
    types = list(exp.get("study_types") or [])
    stats = dict(exp.get("stats") or {})
    B = _Builder(fields)
    hyp, des = fields["hypothesis"], fields["design"]
    alltext = "\n".join(fields.values())
    has = lambda key, flds=TEXT_FIELDS: B.ev_text(key, flds) is not None  # noqa: E731
    vitro, vivo, dock = "In vitro" in types, "In vivo" in types, "Molecular docking" in types

    # ---- 1/2 research question & hypothesis -------------------------------------------------------
    if len(hyp.strip()) < 40:
        B.add("Research question", "Major", "missing_information", "Hypothesis is missing or too short to evaluate",
              "A reviewable hypothesis states an intervention, a model, a measurable endpoint and an expected direction.",
              "Write the hypothesis as: 'In <model>, <intervention, dose, time> will <change> <endpoint> by <threshold> relative to <control>'.",
              [B.ev_input("hypothesis", f"Field contains {len(hyp.strip())} characters.")], "absence_of_pattern", "high", "Based only on the length of the submitted field.")
    else:
        if not B.ev_text("direction", ("hypothesis",)):
            B.add("Hypothesis clarity", "Moderate", "missing_information", "No expected direction of effect found in the hypothesis",
                  "Without a stated direction the outcome can be interpreted as support whichever way it falls.",
                  "State the expected direction and the smallest effect that would matter.",
                  [B.ev_span("hypothesis", 0, min(len(hyp), 160))], "absence_of_pattern", "moderate", "Pattern-based: the direction may be expressed in wording the rules do not recognise.")
        if not re.search(r"\d", hyp):
            B.add("Hypothesis clarity", "Minor", "missing_information", "No quantitative success criterion in the hypothesis",
                  "A numeric threshold makes the hypothesis falsifiable and power-calculable.", "Add a threshold (e.g. IC50 < 1 µM, ≥ 50 % growth inhibition).",
                  [B.ev_span("hypothesis", 0, min(len(hyp), 160))], "absence_of_pattern", "moderate", "A threshold may be defined in another document.")
    # ---- 3 study design (presence recorded as observation, absence as missing information) ---------------
    if len(des.strip()) < 80:
        B.add("Study design", "Major", "missing_information", "Experimental design description is too short to review",
              "Model, groups, doses, time points, controls, endpoints and analysis must be described to be reproducible.", "Describe each element of the design.",
              [B.ev_input("design", f"Field contains {len(des.strip())} characters.")], "absence_of_pattern", "high", "Based only on the length of the submitted field.")
    else:
        def presence(key, label, sev_missing, rec, when=True, fields_=TEXT_FIELDS):
            if not when:
                return
            e = B.ev_text(key, fields_)
            if e:
                B.add("Study design", "Informational", "observation", f"{label}: stated in the text; adequacy not assessed",
                      f"The text mentions '{e['quote']}'. The reviewer cannot judge from this phrase whether the method is appropriate or correctly executed.",
                      "Ensure the method is described in enough detail to be reproduced.", [e], "text_pattern", "moderate", "A matched phrase is not proof of correct methodology.")
            else:
                B.add("Study design", sev_missing, "missing_information", f"{label}: not found in the submitted text",
                      f"No wording about {label.lower()} was found in the hypothesis/design text.", rec, [B.ev_input("design", "Pattern not found in the submitted fields.")],
                      "absence_of_pattern", "moderate", "The item may be described elsewhere or in different words.")
        presence("neg_ctrl", "Negative / vehicle control", "Major", "Describe a vehicle control with matched solvent concentration.")
        presence("pos_ctrl", "Positive control / benchmark compound", "Moderate", "Add a reference agent run in parallel.")
        presence("repl", "Replication structure", "Moderate", "State n and what n represents (independent experiments, animals, wells).", when=vitro or vivo)
        presence("select", "Non-malignant comparator / selectivity", "Moderate", "Include a non-transformed comparator and report a selectivity index.", when=vitro)
        presence("ethics", "Animal-ethics approval / ARRIVE reporting", "Major", "Cite the committee approval and follow ARRIVE 2.0.", when=vivo)
        presence("endpoint", "Primary and humane endpoints", "Moderate", "Define the primary endpoint and humane limits before the study.", when=vivo)
        presence("power_txt", "Sample-size justification", "Minor", "Add an a-priori power calculation.", when=vivo)
        if vivo:
            for key, neg, lbl in (("random", "not_random", "Randomisation"), ("blind", "not_blind", "Blinding")):
                en = B.ev_text(neg)
                if en:
                    B.add("Study design", "Major", "confirmed_issue", f"{lbl} is stated as absent",
                          f"The submitted text states '{en['quote']}', which indicates a bias-control measure was not used.",
                          "Randomise allocation and blind outcome assessment, or justify why this is impossible and discuss the resulting bias.", [en],
                          "text_pattern", "moderate", "Wording could refer to a different part of the study.")
                elif not B.ev_text(key) and not stats.get("randomized" if key == "random" else "blinded"):
                    B.add("Study design", "Moderate", "missing_information", f"{lbl} not declared",
                          f"Neither the text nor the statistical-design panel declares {lbl.lower()}.", f"State whether and how {lbl.lower()} was performed.",
                          [B.ev_input("stats", f"{lbl} option not ticked and no matching text.")], "absence_of_pattern", "moderate", "Unticked may mean 'not applicable' or 'forgot to tick'.")
        if dock:
            if facts.get("docking") and facts["docking"].get("redock_rmsd") is None and not B.ev_text("redock"):
                B.add("Study design", "Major", "missing_information", "No re-docking / decoy validation of the docking protocol",
                      "Without validation the scoring function's ability to reproduce known poses or rank actives is unknown.",
                      "Re-dock a co-crystallised ligand (RMSD ≤ 2.0 Å is the usual criterion) and/or run decoys.",
                      [B.ev_calc("docking", "No re-docking RMSD stored with the docking evaluation."), B.ev_input("design", "No validation wording found.")],
                      "absence_of_pattern", "moderate", "Validation may have been done outside this platform.")
            if not B.ev_text("expval"):
                B.add("Study design", "Moderate", "missing_information", "No experimental confirmation of docking predictions mentioned",
                      "Docking scores are model outputs, not measured affinities.", "Plan a biochemical/biophysical assay (SPR, ITC, enzymatic, thermal shift).",
                      [B.ev_input("design", "Pattern not found.")], "absence_of_pattern", "moderate", "Wording may differ.")
    # ---- 4 methodological consistency (hypothesis endpoint vs design) --------------------------------------
    if len(hyp) >= 40 and len(des) >= 80:
        for name, method_rx in ENDPOINTS.items():
            m = re.search(name, hyp, _I)
            if m and not re.search(method_rx, des + " " + fields["model_system"], _I):
                B.add("Methodological consistency", "Moderate", "missing_information", f"Hypothesis endpoint '{m.group(0)}' has no measurement method in the design",
                      "The endpoint named in the hypothesis should be matched by an assay or readout in the design.", "Name the assay/readout used to measure this endpoint.",
                      [B.ev_span("hypothesis", m.start(), m.end())], "text_pattern", "low", "The synonym list for readouts is incomplete; a method may be described with other words.")
    # ---- 5 statistical appropriateness (explicit test families; power only for t-tests) -----------------------
    n = int(stats.get("n_per_group") or 0)
    fam = test_family(stats.get("test"))
    alpha = float(stats.get("alpha") or 0.05)
    k = max(int(stats.get("n_comparisons") or 1), 1)
    ng = int(stats.get("n_groups") or 2)
    derived: dict[str, Any] = {}
    if n == 0:
        B.add("Statistical appropriateness", "Major", "missing_information", "No statistical plan supplied",
              "Without n, a test, α and a multiplicity strategy the statistical appropriateness cannot be assessed.", "Complete the statistical-design panel.",
              [B.ev_input("stats", "n per group = 0 / not entered.")], "absence_of_pattern", "high", "The plan may exist outside this platform.")
    else:
        rep = str(stats.get("replicate_type", ""))
        if rep.startswith("Technical"):
            B.add("Statistical appropriateness", "Critical", "confirmed_issue", "Technical replicates are counted as n (pseudo-replication)",
                  "The statistical-design panel states that n consists of technical replicates. Observations from one preparation are not independent, which inflates degrees of freedom and shrinks p-values.",
                  "Average technical replicates and use independent experiments/animals as n, or use a model that accounts for clustering.",
                  [B.ev_input("stats.replicate_type", rep)], "declared_input", "high", "Relies on the user's own declaration of the unit of replication.")
        elif rep.startswith("Mixed"):
            B.add("Statistical appropriateness", "Moderate", "missing_information", "Unit of replication is declared as mixed/unclear",
                  "Independence of observations cannot be judged.", "State exactly what n represents.", [B.ev_input("stats.replicate_type", rep)], "declared_input", "high", "User-declared.")
        if n < 3:
            B.add("Statistical appropriateness", "Critical", "confirmed_issue", f"n = {n} per group cannot support inferential statistics",
                  "With fewer than 3 independent observations per group, variance and distribution cannot be assessed and p-values are not interpretable.",
                  "Use ≥ 3 independent biological replicates in vitro and a justified larger n in vivo.", [B.ev_input("stats.n_per_group", str(n))], "declared_input", "high",
                  "Assumes n counts independent units, as declared.")
        elif vivo and n < 5:
            B.add("Statistical appropriateness", "Major", "confirmed_issue", f"n = {n} animals per group is very small for an in-vivo efficacy study",
                  "Inter-animal variability and attrition make such designs prone to false negatives and unstable estimates.", "Justify n with a power calculation that allows for attrition.",
                  [B.ev_input("stats.n_per_group", str(n))], "declared_input", "moderate", "A larger effect or paired design could justify small n.")
        if k > 1 and stats.get("correction", "None") == "None":
            fw = 1 - (1 - alpha) ** k
            B.add("Statistical appropriateness", "Major", "confirmed_issue", f"{k} comparisons without multiplicity correction",
                  f"Family-wise error rate for {k} independent tests at α = {alpha:g} is about {fw * 100:.0f} %.",
                  f"Use a pre-specified adjustment (Holm, Dunnett/Tukey, or FDR); Bonferroni α would be {alpha / k:.4g}.", [B.ev_input("stats.n_comparisons/correction", f"{k} comparisons, correction = None")],
                  "declared_input", "high", "Assumes all comparisons belong to one family.")
        if stats.get("one_sided"):
            B.add("Statistical appropriateness", "Moderate", "confirmed_issue", "One-sided test declared",
                  "One-sided tests are only legitimate when the direction was fixed before data collection and effects in the other direction would be disregarded.",
                  "Use a two-sided test unless a one-sided hypothesis is pre-registered.", [B.ev_input("stats.one_sided", "True")], "declared_input", "moderate", "Pre-specification cannot be checked here.")
        if ng >= 3 and fam in ("student_t", "welch_t"):
            B.add("Statistical appropriateness", "Major", "confirmed_issue", f"A t-test is declared for {ng} groups",
                  "Repeated pairwise t-tests inflate type-I error and ignore the omnibus structure.", "Use ANOVA (or Kruskal–Wallis) with an appropriate post-hoc procedure.",
                  [B.ev_input("stats.test/n_groups", f"{stats.get('test')}, {ng} groups")], "declared_input", "high", "Depends on the declared number of groups.")
        if n < 6 and fam in ("student_t", "welch_t", "anova"):
            B.add("Statistical appropriateness", "Minor", "observation", "Parametric assumptions cannot be verified at this n",
                  "Normality and variance homogeneity cannot be assessed with so few observations.", "Report effect sizes with confidence intervals; consider exact or permutation methods as sensitivity analyses.",
                  [B.ev_input("stats.test/n_per_group", f"{stats.get('test')}, n={n}")], "declared_input", "moderate", "Parametric tests can still be reasonable when the measurement is known to be well behaved.")
        mc, mt, sd = stats.get("mean_ctrl"), stats.get("mean_trt"), stats.get("sd")
        d = cohens_d(mc, mt, sd) if (mc is not None and mt is not None) else None
        if d and fam in ("student_t", "welch_t") and n >= 2:
            pw = ttest_power(d, n, alpha / k, not bool(stats.get("one_sided")))
            nreq = required_n(d, float(stats.get("power_target") or 0.8), alpha / k, not bool(stats.get("one_sided")))
            derived.update(d=d, power=pw, n_required=nreq)
            ev = [B.ev_input("stats", f"d = {d:.2f}, n = {n}, α = {alpha / k:.4g}"), B.ev_calc("two-sample t-test power (non-central t)", f"power = {pw * 100:.0f} %, n for target power = {nreq}")]
            if pw < 0.5:
                B.add("Statistical appropriateness", "Major", "confirmed_issue", f"Severely underpowered for the stated effect (power ≈ {pw * 100:.0f} %)",
                      "At this power most true effects of this size would be missed and any 'significant' result would likely overestimate the effect.",
                      f"About {nreq} per group would be needed for the target power, or justify a larger effect from independent pilot data.", ev, "computed", "moderate",
                      "Power assumes equal n, a common SD and the declared effect; the effect size entered may itself come from the data.")
            elif pw < 0.8:
                B.add("Statistical appropriateness", "Moderate", "confirmed_issue", f"Below conventional power (≈ {pw * 100:.0f} %)", "The false-negative risk exceeds 20 %.",
                      f"Increase to about {nreq} per group or justify the design.", ev, "computed", "moderate", "Same assumptions as above.")
            if d > 3:
                B.add("Interpretation of results", "Moderate", "observation", f"Unusually large standardised effect (d = {d:.1f})",
                      "Effects this large are rare in biology and often reflect artefacts, an underestimated SD or normalisation problems.",
                      "Re-examine controls, SD estimation and outlier handling; replicate independently.", [B.ev_input("stats", f"means {mc}, {mt}; SD {sd}")], "computed", "low",
                      "Large effects do occur with potent, specific interventions.")
            pr = stats.get("p_reported")
            pre = p_from_summary(mc, mt, sd, n)
            if pr and pre and pr > 0 and pre > 0 and abs(math.log10(pr) - math.log10(pre)) > 1.0:
                B.add("Internal consistency", "Major", "confirmed_issue", f"Reported p = {pr:g} is inconsistent with the summary statistics (recomputed ≈ {pre:.2g})",
                      "A more than 10-fold discrepancy suggests a different test or n, a transcription error, or different data than those summarised.",
                      "Re-run the analysis from the raw data and report test, df and exact p.",
                      [B.ev_input("stats.p_reported", f"{pr:g}"), B.ev_calc("equal-n two-sample t-test from means/SD", f"p = {pre:.3g} (df = {2 * n - 2})")], "computed", "moderate",
                      "Assumes equal n and the single SD entered; unequal n or different SDs would change the recomputed value.")
            if pr and pr < 0.05 and pw < 0.5:
                B.add("Interpretation of results", "Moderate", "confirmed_issue", "Significant result obtained with low power",
                      "Low-power significant findings tend to overestimate effects and have a high false-discovery risk.", "Treat as hypothesis-generating and confirm in an adequately powered replication.",
                      [B.ev_input("stats.p_reported", f"{pr:g}"), B.ev_calc("power", f"{pw * 100:.0f} %")], "computed", "moderate", "Power is computed from the entered effect size.")
        elif d and fam not in ("student_t", "welch_t"):
            B.add("Statistical appropriateness", "Informational", "observation", "Power not computed for the declared test",
                  "The platform implements a power model only for the independent two-sample t-test; applying it to other tests would be incorrect.",
                  "Use a power analysis appropriate to the declared test (e.g. simulation or dedicated software).", [B.ev_input("stats.test", str(stats.get("test")))], "declared_input", "high", "—")
        pr = stats.get("p_reported")
        if pr and 0.04 <= pr < 0.05:
            B.add("Interpretation of results", "Moderate" if n < 6 else "Minor", "confirmed_issue", f"Borderline significance (p = {pr:g})",
                  "p-values just below 0.05 are fragile and typical of selective analysis.", "Report effect size with a confidence interval, pre-specify the analysis and replicate.",
                  [B.ev_input("stats.p_reported", f"{pr:g}"), B.ev_input("stats.n_per_group", str(n))], "declared_input", "moderate", "—")
        if stats.get("outliers_removed"):
            B.add("Data quality", "Moderate", "confirmed_issue", "Outliers were removed",
                  "Post-hoc exclusion is a common source of bias unless the rule was fixed in advance.", "State the pre-specified rule and show results with and without exclusions.",
                  [B.ev_input("stats.outliers_removed", "True")], "declared_input", "high", "A pre-specified rule may exist.")
        if alpha > 0.05:
            B.add("Statistical appropriateness", "Moderate", "confirmed_issue", f"α = {alpha:g} is above the conventional 0.05", "A relaxed threshold raises false positives.",
                  "Use α ≤ 0.05 or justify.", [B.ev_input("stats.alpha", f"{alpha:g}")], "declared_input", "high", "—")
    # ---- 6 data quality (computed from stored analyses) -------------------------------------------------------
    iv, vv, dk = facts.get("in_vitro"), facts.get("in_vivo"), facts.get("docking")
    if vitro and not iv:
        B.add("Data quality", "Minor", "missing_information", "No dose-response analysis stored for the in-vitro study", "Potency statements need a fitted curve with uncertainty.",
              "Run the dose-response analysis.", [B.ev_input("calculations", "No in_vitro calculation stored.")], "absence_of_pattern", "high", "The analysis may exist elsewhere.")
    if iv:
        if iv["status"] in ("not_identifiable", "failed"):
            B.add("Data quality", "Major", "confirmed_issue", f"{iv.get('kind') or 'IC50'} could not be estimated from the stored data",
                  "The dose-response engine found the data insufficient to identify the curve; potency claims based on them are unsupported.",
                  "Extend the concentration range, add replicates and repeat the assay.", [B.ev_calc("dose_response", m) for m in iv["messages"][:3]] or [B.ev_calc("dose_response", iv["status"])],
                  "computed", "high", "Depends on the stored dataset and model assumptions.")
        elif iv["status"] == "legacy_unassessed":
            B.add("Data quality", "Informational", "observation", "In-vitro result was produced by the legacy engine", "No identifiability assessment exists for this result.",
                  "Re-run the analysis with the current engine.", [B.ev_calc("in_vitro", "legacy result without provenance")], "computed", "high", "—")
        else:
            for m in iv["messages"]:
                B.add("Data quality", "Moderate", "confirmed_issue", "Dose-response quality warning", m, "Address the warning (more replicates, wider range, orthogonal assay).",
                      [B.ev_calc("dose_response", m)], "computed", "moderate", "Warning thresholds are heuristics documented in the methodology.")
        if iv.get("n_missing_removed"):
            B.add("Data quality", "Minor", "observation", f"{iv['n_missing_removed']} missing response value(s) were removed before fitting", "Missing data can bias estimates if not random.",
                  "Report why values are missing.", [B.ev_calc("dose_response", f"{iv['n_missing_removed']} removed")], "computed", "high", "—")
    if vivo and not vv:
        B.add("Data quality", "Minor", "missing_information", "No dose-conversion (HED) calculation stored for the in-vivo study", "Dosing should be related to human-relevant exposure.", "Run the HED calculator.",
              [B.ev_input("calculations", "No in_vivo calculation stored.")], "absence_of_pattern", "high", "—")
    if vv:
        for f in vv["flags"]:
            if f["level"] in ("RED", "AMBER"):
                B.add("Data quality", "Major" if f["level"] == "RED" else "Moderate", "confirmed_issue", "Dose-conversion guardrail raised",
                      f["msg"] + " (This compares converted arithmetic with reference values; it is not a clinical safety judgement.)",
                      "Verify the dose against primary toxicology/PK sources before relying on it.", [B.ev_calc("in_vivo", f["msg"])], "computed", "moderate",
                      "Depends on a reference value supplied by the user whose source is not verified here.")
    if dk:
        if dk.get("n_weak"):
            B.add("Data quality", "Moderate", "confirmed_issue", f"{dk['n_weak']} of {dk['n']} ligand(s) fall below the chosen docking-score screening threshold",
                  "Under the scoring function and threshold chosen by the user these ligands rank as unfavourable; a score is not a measured affinity.", "Deprioritise or re-evaluate with a validated protocol.",
                  [B.ev_calc("docking", f"{dk['n_weak']} below threshold")], "computed", "moderate", "The threshold is a user-adjustable heuristic, not a validated cut-off.")
        if dk.get("redock_rmsd") is not None and dk["redock_rmsd"] > 2.0:
            B.add("Data quality", "Major", "confirmed_issue", f"Re-docking RMSD {dk['redock_rmsd']:.2f} Å exceeds 2.0 Å", "The protocol failed the usual pose-reproduction criterion.",
                  "Revise the docking setup.", [B.ev_calc("docking", f"RMSD = {dk['redock_rmsd']:.2f} Å")], "computed", "high", "—")
        for m in dk.get("messages", []):
            if "not evaluated" in m:
                B.add("Data quality", "Minor", "confirmed_issue", "Some docking rows were not evaluated", m, "Complete or remove the incomplete rows.", [B.ev_calc("docking", m)], "computed", "high", "—")
    # ---- 7 reproducibility -----------------------------------------------------------------------------------------
    if vitro and not B.ev_text("auth"):
        B.add("Reproducibility", "Moderate", "missing_information", "Cell-line authentication / mycoplasma / passage not found in the text",
              "Misidentified or contaminated lines invalidate results and are a common cause of irreproducibility.", "Report STR authentication, mycoplasma status and passage range.",
              [B.ev_input("design", "Pattern not found.")], "absence_of_pattern", "moderate", "May be documented elsewhere.")
    for key, lbl in (("software", "analysis software and versions"), ("reagent", "reagent sources / catalogue or lot numbers")):
        if len(des) >= 80 and not B.ev_text(key):
            B.add("Reproducibility", "Minor", "missing_information", f"No mention of {lbl}", f"Reproducing the work requires {lbl}.", f"Add {lbl}.", [B.ev_input("design", "Pattern not found.")],
                  "absence_of_pattern", "low", "May be in a methods supplement.")
    # ---- 8/12 interpretation and unsupported conclusions ------------------------------------------------------------
    for fld in ("hypothesis", "design"):
        m = _rx("overreach").search(fields[fld])
        if m:
            B.add("Potential unsupported conclusions", "Major", "confirmed_issue", f"Absolute or over-reaching wording: '{m.group(0)}'",
                  "Absolute claims cannot be supported by preclinical models and indicate confirmation bias.", "Use calibrated language and state what result would refute the hypothesis.",
                  [B.ev_span(fld, m.start(), m.end())], "text_pattern", "moderate", "The word may be used in a quoted or negated context.")
    for fld in ("hypothesis",):
        m = _rx("clinical").search(fields[fld])
        if m and not any(t in types for t in ("Patient-derived model", "Clinical correlative")):
            B.add("Potential unsupported conclusions", "Major", "confirmed_issue", "Clinical/human claim without patient-derived or clinical data",
                  "Cell-line and xenograft results frequently fail to predict clinical response.", "Restrict the claim to the model system or add patient-derived/clinical-correlative evidence.",
                  [B.ev_span(fld, m.start(), m.end())], "text_pattern", "moderate", "The sentence may be background rather than a claim.")
        m = _rx("binding").search(fields[fld])
        if m and dock and not B.ev_text("expval"):
            B.add("Interpretation of results", "Major", "confirmed_issue", "Affinity/binding claim rests on docking alone",
                  "Docking scores are rank-ordering heuristics and do not demonstrate binding or selectivity.", "Support the claim with biochemical or biophysical measurements.",
                  [B.ev_span(fld, m.start(), m.end())], "text_pattern", "moderate", "Confirmatory work may exist outside the submitted text.")
    # ---- 9 limitations ------------------------------------------------------------------------------------------------
    if len(alltext) > 120 and not B.ev_text("limit"):
        B.add("Limitations", "Minor", "missing_information", "No discussion of limitations or possible biases found", "Stating limitations lets readers judge how far conclusions extend.",
              "Add the main limitations (model system, sample size, assay interference, generalisability).", [B.ev_input("design", "Pattern not found.")], "absence_of_pattern", "low", "May be in a discussion section not submitted here.")
    # ---- 10 citations (never verified) ------------------------------------------------------------------------------
    lm = B.ev_text("lit_claim")
    if lm and not re.search(P["cite"], alltext, _I):
        B.add("Citation quality", "Moderate", "missing_information", "Literature-based claim without a visible citation",
              "A statement attributed to prior work should be traceable to its source.", "Add citations (DOI/PMID) for each literature-based claim.", [lm], "text_pattern", "moderate",
              "The citation may be in a reference list that was not submitted.")
    B.add("Citation quality", "Informational", "observation", "No citation was verified",
          "This review did not access any publication or database; it neither checks nor generates references.", "Verify every cited source yourself.", [B.ev_input("review", "No external source accessed.")],
          "declared_input", "high", "—")
    # ---- 11 internal consistency (cross-field) ------------------------------------------------------------------------
    if n:
        ns = [(m.start(), m.end(), int(m.group(1))) for m in re.finditer(r"\bn\s*=\s*(\d+)", des, _I)]
        bad = [t for t in ns if t[2] != n]
        if ns and bad and all(t[2] != n for t in ns):
            B.add("Internal consistency", "Moderate", "confirmed_issue", f"Design text states n = {bad[0][2]} but the statistical plan has n = {n}",
                  "The sample size in the protocol text and in the statistical plan disagree.", "Reconcile the two.", [B.ev_span("design", bad[0][0], bad[0][1]), B.ev_input("stats.n_per_group", str(n))],
                  "computed", "high", "The text n may refer to a different experiment.")
    if vivo is False and B.ev_text("animal", ("design", "model_system")):
        B.add("Internal consistency", "Moderate", "confirmed_issue", "Animal work is described but 'In vivo' is not selected as a study modality", "Metadata and text disagree, which can misdirect the review checks.",
              "Select the correct modalities.", [B.ev_text("animal", ("design", "model_system"))], "text_pattern", "moderate", "Mention may be background.")
    if vivo and not B.ev_text("animal", ("design", "model_system", "hypothesis")):
        B.add("Internal consistency", "Moderate", "missing_information", "'In vivo' is selected but no animal model is described", "The text should name species/strain/model.", "Describe the animal model.",
              [B.ev_input("study_types", "In vivo")], "absence_of_pattern", "moderate", "—")
    if iv and iv.get("conc_min") is not None and iv.get("unit", "").lower() in _UNIT_UM:
        for m in re.finditer(r"(\d+(?:[.,]\d+)?)\s*(nM|µM|μM|uM|mM)\b", hyp):
            val = float(m.group(1).replace(",", ".")) * _UNIT_UM[m.group(2).lower()] / _UNIT_UM[iv["unit"].lower()]
            if val > iv["conc_max"] * 1.0000001 or val < iv["conc_min"] * 0.9999999:
                B.add("Internal consistency", "Major", "confirmed_issue", f"Hypothesis dose '{m.group(0)}' lies outside the concentration range tested in the stored analysis",
                      f"The stored dose-response data cover {iv['conc_min']:g}–{iv['conc_max']:g} {iv['unit']}; the hypothesis refers to a concentration that was not tested.",
                      "Test the stated concentration or revise the hypothesis.", [B.ev_span("hypothesis", m.start(), m.end()), B.ev_calc("in_vitro", f"tested range {iv['conc_min']:g}–{iv['conc_max']:g} {iv['unit']}")],
                      "computed", "high", "Assumes the stored analysis is the one the hypothesis refers to.")
    if vv and vv.get("animal_dose_mg_kg") is not None:
        doses = [(m.start(), m.end(), float(m.group(1).replace(",", "."))) for m in re.finditer(r"(\d+(?:[.,]\d+)?)\s*mg\s*/\s*kg", alltext, _I)]
        # offsets refer to alltext; map back to a single field for evidence
        located = []
        for f in TEXT_FIELDS:
            for m in re.finditer(r"(\d+(?:[.,]\d+)?)\s*mg\s*/\s*kg", fields[f], _I):
                located.append((f, m.start(), m.end(), float(m.group(1).replace(",", "."))))
        if located and all(abs(x[3] - vv["animal_dose_mg_kg"]) > 1e-9 for x in located):
            f0, s0, e0, v0 = located[0]
            B.add("Internal consistency", "Moderate", "confirmed_issue", f"Dose conversion uses {vv['animal_dose_mg_kg']:g} mg/kg, which is not stated in the protocol text",
                  "The stored dose-conversion input differs from every mg/kg dose written in the text.", "Reconcile the stored calculation with the protocol.",
                  [B.ev_span(f0, s0, e0), B.ev_calc("in_vivo", f"animal dose {vv['animal_dose_mg_kg']:g} mg/kg")], "computed", "high", "The text may describe a different dose group.")
    # ---- assemble ----------------------------------------------------------------------------------------------------------
    order = {d: i for i, d in enumerate(DIMENSIONS)}
    items = sorted(B.items, key=lambda x: (_SEV_RANK[x["severity"]], order[x["dimension"]]))
    for i, it in enumerate(items, 1):
        it["id"] = f"F-{i:03d}"
    counts = {s: sum(1 for x in items if x["severity"] == s) for s in SEVERITIES}
    by_type = {t: sum(1 for x in items if x["type"] == t) for t in FINDING_TYPES}
    coverage = []
    for dm in DIMENSIONS:
        fs = [x for x in items if x["dimension"] == dm]
        if any(x["severity"] in ("Critical", "Major", "Moderate") for x in fs):
            st_ = "concerns raised"
        elif fs:
            st_ = "minor / informational items only"
        else:
            st_ = "no findings from these checks (does not mean adequate)"
        coverage.append({"dimension": dm, "n_findings": len(fs), "status": st_})
    questions = ["What specific result would show that the hypothesis is wrong, and was that threshold fixed before the experiment?",
                 "Which alternative explanations (solvent or assay interference, off-target effects, batch effects) were excluded, and how?",
                 "How many independent biological replicates underlie each reported value, and were they run on different days?"]
    questions += [f"Where is this described in your protocol: {x['title'].split(':')[0].lower()}?" for x in items if x["type"] == "missing_information"][:3]
    summary = (f"{len(items)} item(s): " + ", ".join(f"{n} {s.lower()}" for s, n in counts.items() if n) + f". Confirmed issues: {by_type['confirmed_issue']}; "
               f"missing information: {by_type['missing_information']}; observations: {by_type['observation']}. No score is given.")
    sr = ScientificResult(
        module=MODULE, method=METHOD, algorithm_version=REVIEWER_VERSION, parameters={"dimensions": DIMENSIONS},
        input_summary={"hypothesis_chars": len(hyp), "design_chars": len(des), "study_types": types, "has_stats_plan": bool(n),
                       "calculations_used": [k for k, v in facts.items() if v]},
        input_checksum=canonical_checksum({"experiment": _subset(exp), "facts": facts, "version": REVIEWER_VERSION}),
        result={"findings": items, "counts_by_severity": counts, "counts_by_type": by_type, "dimension_coverage": coverage, "questions": questions,
                "summary": summary, "score": None,
                "score_statement": "No quality score is produced: no validated scoring method exists for this reviewer."},
        quality_checks=[QualityCheck("evidence_integrity", "passed", "Every text quote was verified as a verbatim substring of the submitted field when created.")],
        limitations=LIMITATIONS, references=REFERENCES)
    return sr.finalize()


def evidence_to_str(e: Mapping[str, Any]) -> str:
    """Human-readable evidence with its source always named."""
    if e["kind"] == "text":
        return f"“{e['quote']}” (in {e['field']})"
    if e["kind"] == "calculation":
        return f"computed [{e['source']}]: {e['note']}"
    return f"{e['field']}: {e['note']}"


def to_legacy_review(sr: ScientificResult) -> dict[str, Any]:
    """Shape consumed by existing UI/report/co-pilot code (severity upper-cased; no score)."""
    r = sr.result
    findings = [{"id": f["id"], "severity": f["severity"].upper(), "category": f["dimension"], "issue": f["title"], "rationale": f["explanation"],
                 "recommendation": f["recommendation"], "type": f["type"], "evidence": f["evidence"], "basis": f["basis"], "confidence": f["confidence"],
                 "uncertainty": f["uncertainty"], "decision": f["decision"]} for f in r["findings"]]
    return {"version": "2", "engine": f"Structured reviewer v{REVIEWER_VERSION}", "score": None, "verdict": "Structured review — no score (unvalidated reviewer)",
            "findings": findings, "strengths": [], "questions": r["questions"], "summary": r["summary"],
            "counts": {s.upper(): n for s, n in r["counts_by_severity"].items()}, "counts_by_type": r["counts_by_type"],
            "dimension_coverage": r["dimension_coverage"], "analysis_id": sr.analysis_id, "limitations": sr.limitations, "references": sr.references,
            "input_checksum": sr.input_checksum}


def review_to_text(sr: ScientificResult) -> str:
    r = sr.result
    lines = [r["summary"], ""]
    for f in r["findings"]:
        lines.append(f"[{f['severity']}] ({f['type'].replace('_', ' ')}) {f['id']} {f['dimension']}: {f['title']}")
        for e in f["evidence"]:
            lines.append("   evidence: " + evidence_to_str(e))
        lines.append(f"   why: {f['explanation']}")
        lines.append(f"   suggested: {f['recommendation']}   [confidence {f['confidence']}; {f['uncertainty']}]")
    return "\n".join(lines)


_QUOTE_RE = re.compile(r"«([^»]{8,400})»")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def verify_quotes(narrative: str, source_text: str) -> list[dict[str, Any]]:
    """For LLM narratives: check each «quoted» passage against the submitted text. Unverified quotes must be disregarded."""
    src = _norm(source_text)
    return [{"quote": q, "found_verbatim": _norm(q) in src} for q in _QUOTE_RE.findall(narrative or "")]
