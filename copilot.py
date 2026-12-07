"""Research co-pilot: evidence-separated answers (no Streamlit imports).

Every answer has three labelled sections:
  1. Evidence from your stored data — each item carries a reference id (e.g. [calc#12:in_vitro]) pointing at a record the user can open;
  2. General explanation — general knowledge, explicitly NOT drawn from the user's data and NOT verified against any source;
  3. Not known / needed from you — missing information and open questions.

Policy (enforced in code and tests): no clinical or patient-specific dosing/treatment recommendations; no generated citations
(references are never invented); the co-pilot never modifies stored data; LLM answers are post-checked against the evidence
(unknown references, unverifiable «quotes», numbers that appear nowhere in the evidence).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

SECTION_E = "Evidence from your stored data"
SECTION_G = "General explanation (general knowledge — not taken from your data and not verified against sources here)"
SECTION_N = "Not known / needed from you"
BANNER = ("_I report what is stored in your workspace plus general knowledge. I do not verify literature, I never change your data, and nothing here is a "
          "clinical recommendation._")

CLINICAL_REFUSAL = ("I can't give clinical or patient-specific advice — no dosing, treatment, schedule or safety recommendations for people or patients. "
                    "That decision belongs to qualified clinicians, the approved protocol and your safety/ethics committee.\n\n"
                    "What I can do for your research: explain how an animal-to-human dose *conversion* is calculated and which assumptions it makes, check the consistency "
                    "of your stored experiment, statistics and analyses, and list what information is missing.")
CITATION_REFUSAL = ("I can't provide or verify references: I have no access to the literature here and I never invent papers, authors, DOIs or findings.\n\n"
                    "What you can do: search PubMed, Europe PMC, Crossref or OpenAlex yourself, then paste a DOI/PMID you already have and I can help you organise what the "
                    "source says *after you have read it*. I can also help you formulate search terms for your question.")


@dataclass(frozen=True)
class Evidence:
    ref: str
    text: str
    tags: frozenset[str] = field(default_factory=frozenset)


@dataclass
class CopilotAnswer:
    markdown: str
    refs_used: list[str]
    kind: str  # "answer" | "policy_clinical" | "policy_citation"


def _g(x: Any, nd: int = 4) -> str:
    try:
        return f"{float(x):.{nd}g}"
    except (TypeError, ValueError):
        return "—"


_DIM_TAGS = {"Research question": {"hypothesis"}, "Hypothesis clarity": {"hypothesis"}, "Study design": {"design"}, "Methodological consistency": {"design"},
             "Reproducibility": {"design"}, "Limitations": {"design"}, "Statistical appropriateness": {"stats"}, "Data quality": {"data"},
             "Interpretation of results": {"interpretation"}, "Potential unsupported conclusions": {"interpretation"}, "Internal consistency": {"interpretation", "design"},
             "Citation quality": {"literature"}}


def _clip(s: str, n: int = 600) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[:n] + " …[truncated]"


def collect_evidence(case: Mapping[str, Any], exps: Sequence[Mapping[str, Any]], calcs: Sequence[Mapping[str, Any]], critiques: Sequence[Mapping[str, Any]],
                     notes: Sequence[Mapping[str, Any]], decisions: Mapping[int, Mapping[str, tuple[str, str]]] | None = None, max_exps: int = 3) -> list[Evidence]:
    """Facts that actually exist in the workspace, each with a reference id. Nothing is inferred or added."""
    decisions = decisions or {}
    out: list[Evidence] = []
    for e in list(exps)[:max_exps]:
        eid = e["id"]
        if (e.get("hypothesis") or "").strip():
            out.append(Evidence(f"exp#{eid}:hypothesis", f"Hypothesis of “{e['title']}”: «{_clip(e['hypothesis'])}»", frozenset({"hypothesis", "design"})))
        if (e.get("design") or "").strip():
            out.append(Evidence(f"exp#{eid}:design", f"Design text of “{e['title']}”: «{_clip(e['design'])}»", frozenset({"design"})))
        s = e.get("stats") or {}
        if s.get("n_per_group"):
            out.append(Evidence(f"exp#{eid}:stats", (f"Statistical plan: n = {s.get('n_per_group')} per group, {s.get('n_groups', 2)} group(s), test = {s.get('test', '—')}, "
                                                    f"comparisons = {s.get('n_comparisons', 1)}, correction = {s.get('correction', 'None')}, α = {s.get('alpha', 0.05)}, "
                                                    f"replicate unit = {s.get('replicate_type', '—')}"), frozenset({"stats"})))
        seen = set()
        for c in [c for c in calcs if c["experiment_id"] == eid]:      # newest first
            if c["kind"] in seen:
                continue
            seen.add(c["kind"])
            r, ex = c["results"], ("SYNTHETIC EXAMPLE (not real data) — " if "SYNTHETIC EXAMPLE" in (c.get("label") or "") else "")
            ref = f"calc#{c['id']}:{c['kind']}"
            if c["kind"] == "in_vitro":
                if r.get("status") in ("not_identifiable", "failed"):
                    txt = f"{ex}{r.get('kind', 'IC50')} NOT identifiable from the stored data. Reasons: " + "; ".join(f["msg"] for f in r.get("flags", [])[:3])
                else:
                    ci = r.get("ic50_ci")
                    txt = (f"{ex}Relative {r.get('kind', 'IC50')} = {_g(r.get('ic50'))} {r.get('unit', '')}" + (f" (approx. 95 % CI {_g(ci[0])}–{_g(ci[1])})" if ci else "")
                           + f"; Hill slope {_g(r.get('hill'), 3)}; R² {_g(r.get('r2'), 3)}; warnings: " + (" | ".join(f['msg'] for f in r.get("flags", [])[:2]) or "none"))
                out.append(Evidence(ref, txt, frozenset({"dose_response", "data"})))
            elif c["kind"] == "in_vivo":
                txt = (f"{ex}{r.get('species')}, {r.get('drug') or 'unnamed agent'}: animal dose {_g(r.get('animal_dose_mg_kg'))} mg/kg → HED {_g(r.get('hed_mg_kg'))} mg/kg "
                       f"({_g(r.get('hed_mg_m2'))} mg/m²), total {_g(r.get('human_total_mg'))} mg for {_g(r.get('human_bw'))} kg (conversion arithmetic only)")
                if r.get("ref_max_mg_m2"):
                    txt += (f"; user-supplied reference {_g(r['ref_max_mg_m2'])} mg/m² ({r.get('ref_kind') or 'reference'}; source: {r.get('ref_source') or 'not recorded'}); "
                            f"converted dose = {_g((r.get('ref_ratio') or 0) * 100, 3)} % of it")
                warn = [f["msg"] for f in r.get("flags", []) if f.get("level") in ("RED", "AMBER")][:3]
                txt += "; warnings: " + (" | ".join(warn) or "none")
                out.append(Evidence(ref, txt, frozenset({"dose", "data"})))
            elif c["kind"] == "docking":
                txt = (f"{ex}{r.get('n')} ligand(s) evaluated for {r.get('target') or 'an unnamed target'}; best-ranked {r.get('best')} ({_g(r.get('best_dg'))} {r.get('score_unit', 'kcal/mol')}, "
                       f"reported score, not an affinity); {r.get('n_weak')} below the user-set threshold; {r.get('n_dropped', 0)} row(s) not evaluated; re-docking RMSD "
                       + (f"{_g(r.get('redock_rmsd'), 3)} Å (user-supplied)" if r.get("redock_rmsd") is not None else "not supplied"))
                out.append(Evidence(ref, txt, frozenset({"docking", "data"})))
        ks = [k for k in critiques if k["experiment_id"] == eid]
        if ks:
            k = ks[0]
            rev = k.get("review") or {}
            if rev.get("version") == "2":
                dm = decisions.get(k["id"], {})
                cnt = ", ".join(f"{n} {s.lower()}" for s, n in (rev.get("counts") or {}).items() if n) or "no findings"
                out.append(Evidence(f"review#{k['id']}", f"Structured review (no score; AI-generated, not validated): {cnt}", frozenset({"review"})))
                shown = [f for f in rev.get("findings", []) if f["severity"] in ("CRITICAL", "MAJOR", "MODERATE")][:8]
                for f in shown:
                    d = dm.get(f["id"], ("pending", ""))[0]
                    ev = "; ".join((f"«{x['quote']}»" if x["kind"] == "text" else x.get("note", "")) for x in f.get("evidence", [])[:2])
                    tags = set(_DIM_TAGS.get(f["category"], set())) | {"review"}
                    t = f["issue"].lower()
                    if "ic50" in t or "ec50" in t or "dose-response" in t: tags.add("dose_response")
                    if "dose-conversion" in t or "dose conversion" in t: tags.add("dose")
                    if "docking" in t: tags.add("docking")
                    out.append(Evidence(f"review#{k['id']}:{f['id']}", f"[{f['severity'].title()}, {f['type'].replace('_', ' ')}, researcher decision: {d}] {f['issue']} — evidence: {ev}", frozenset(tags)))
            else:
                out.append(Evidence(f"review#{k['id']}", f"A legacy review exists ({k.get('engine')}); its score is an unvalidated heuristic and it is not itemised here.", frozenset({"review"})))
    for n in list(notes)[:5]:
        out.append(Evidence(f"note#{n['id']}", f"Note [{n['note_type']}] {n['title']}: {_clip(n.get('body') or '', 200)}", frozenset({"notes"})))
    return out


# ---------------------------------------------------------------------------
# request classification (policy)
# ---------------------------------------------------------------------------
_CLINICAL = re.compile(r"\b(my patients?|the patients?|for (a|the|my) patients?|prescrib\w*|treatment plan|treatment regimen|regimen for|"
                       r"should i (give|take|administer|prescribe|dose)|how much (should|can|do) (i|we) (give|take|administer)|recommend(ed)? (a )?(dose|dosage|treatment|regimen|schedule|therapy)|"
                       r"dosing schedule|dose for (a |the )?(human|person|child|adult)|is (it|this|that) (dose )?safe (for|to give|to take)|safe (dose|to administer) (for|in) (humans?|patients?|people))\b", re.I)
_CITATION = re.compile(r"\b(give me|provide|suggest|find|list|cite|recommend)\b.{0,40}\b(references?|citations?|papers?|publications?|articles?|dois?|pmids?|sources?)\b|"
                       r"\b(references?|citations?|papers?) (for|on|about|supporting)\b|\bwhat (papers?|studies) (show|support|say)\b", re.I)


def classify_request(question: str) -> dict[str, bool]:
    return {"clinical": bool(_CLINICAL.search(question)), "citation": bool(_CITATION.search(question))}


# ---------------------------------------------------------------------------
# general knowledge (explicitly labelled; no sources implied)
# ---------------------------------------------------------------------------
GLOSSARY = {
    "ic50": "The concentration giving a half-maximal inhibitory response in a given assay. The *relative* IC50 is halfway between the fitted top and bottom plateaus; the *absolute* IC50 is where the curve crosses a fixed response level (e.g. 50 %). Values depend on assay, cell line, exposure time and normalisation.",
    "ec50": "The concentration giving a half-maximal response for a stimulatory effect; relative and absolute definitions parallel those of the IC50.",
    "hill slope": "The steepness of a dose-response curve around its midpoint. Its sign shows the direction of the curve under the chosen parameterisation; very steep or very shallow values deserve scrutiny.",
    "hed": "Human-equivalent dose: an animal dose scaled to a human dose by body-surface area (Km factors). It is arithmetic; it says nothing about safety, efficacy or exposure.",
    "noael": "No-observed-adverse-effect level: the highest dose tested in a study without adverse findings. It depends on study design and endpoints.",
    "mtd": "Maximum tolerated dose: the highest dose without unacceptable toxicity under a defined study design.",
    "p-value": "The probability of data at least as extreme as observed if the null hypothesis and all model assumptions were true. It is not the probability that the hypothesis is true and it does not measure biological importance.",
    "effect size": "A standardised measure of the magnitude of a difference (e.g. Cohen's d = mean difference / SD). Unlike a p-value it does not shrink or grow with sample size.",
    "power": "The probability that a test detects a true effect of a stated size at the chosen α. Low power increases false negatives and inflates the effect sizes of significant results.",
    "fdr": "False discovery rate: the expected proportion of false positives among the findings called significant. Benjamini–Hochberg controls it under independence or positive dependence.",
    "rmsd": "Root-mean-square deviation between two sets of atom positions. In re-docking it compares the docked pose with the crystallographic pose; ≤ 2 Å is a commonly used acceptance criterion.",
    "docking score": "A model output of one scoring function used to rank poses/ligands. It is not a measured binding affinity and is not comparable across programs.",
    "vehicle control": "A control treated with the solvent alone at the same concentration as in the treated samples, to separate drug effects from solvent effects.",
    "pseudo-replication": "Treating non-independent measurements (e.g. wells from one preparation) as independent replicates, which makes results look more certain than they are.",
    "identifiability": "Whether a model's parameters can be estimated uniquely from the available data. Data that do not cover the response range may not identify an IC50.",
    "lack of fit": "Systematic deviation of the data from the fitted model, assessed against the scatter among true replicates.",
}
GENERAL = {
    "dose": ["The Km method converts a dose by body-surface area: HED (mg/kg) = animal dose (mg/kg) × Km_animal / 37; HED (mg/m²) = animal dose × Km_animal. It is a published scaling method, i.e. arithmetic.",
             "It does not replace pharmacokinetic, pharmacodynamic, toxicological or clinical assessment, and it is not valid for biologics (antibodies, proteins).",
             "A converted dose being 'below' some number does not mean it is safe; a reference value is only as good as its source."],
    "stats": ["Match the test to the design (independent vs paired data, number of groups, distribution); one test cannot stand in for another.",
              "The unit of replication must be independent (animals, independent experiments), not technical wells from one preparation.",
              "With several comparisons, decide the family in advance and control the error rate (e.g. Holm, Dunnett/Tukey, FDR). Report effect sizes with confidence intervals, not p-values alone."],
    "dose_response": ["A four-parameter curve needs data that reach both plateaus and bracket the midpoint; otherwise the IC50 is an extrapolation.",
                      "Relative and absolute IC50 are different quantities; state which one you report and on what response scale.",
                      "Residual patterns, replicate scatter and lack-of-fit tests show whether the model suits the data; a high R² alone does not."],
    "docking": ["Docking scores rank poses under one scoring function; they are not affinities and cannot demonstrate binding, activity or selectivity.",
                "Validate the protocol (re-docking RMSD, decoys) and confirm top candidates with biochemical or biophysical assays."],
    "design": ["Typical safeguards are a matched vehicle control, a positive/benchmark control, independent biological replicates, randomisation, blinded assessment, pre-specified endpoints and a sample-size justification.",
               "Mentioning a safeguard is not the same as doing it correctly; describe the method well enough to reproduce it."],
    "hypothesis": ["A testable hypothesis names an intervention, a model, a measurable endpoint, a direction and a threshold, and states what result would refute it.",
                   "Define the primary endpoint before collecting data to avoid outcome switching."],
    "review": ["Automated review findings are prompts for you to check, not verdicts; 'missing information' means a pattern was not found in the text, not that something was done wrongly."],
    "interpretation": ["Statistical significance is not biological importance, and in-vitro or xenograft results do not by themselves predict clinical outcomes."],
}
_QUESTIONS = {
    "dose": ["Which exposure measure (Cmax/AUC, free fraction) links your animal dose to the in-vitro potency you observed?"],
    "stats": ["Which comparisons were planned before seeing the data, and what exactly is n in each group?"],
    "dose_response": ["Which concentrations define each plateau, and were replicates run on independent days?"],
    "docking": ["Which experiment would confirm or refute the top-ranked ligand's binding?"],
    "design": ["What result would convince you that the hypothesis is wrong, and was that threshold fixed in advance?"],
    "hypothesis": ["What is the smallest effect that would matter biologically?"],
}

_INTENTS = [("dose", r"\b(dose|dosage|dosing|mg/kg|hed|conversion|convert|km|noael|mtd)\b"),
            ("stats", r"(statist|power|sample size|\bn\b|p-?value|significan|replicate|anova|t-?test|multiple|correction|effect size|confidence)"),
            ("dose_response", r"(ic50|ec50|viability|dose-response|curve|potency|hill|plateau|\bfit)"),
            ("docking", r"(dock|binding|affinity|ligand|pocket|kcal|rmsd)"),
            ("design", r"(control|design|protocol|randomi|blind|bias|weakness|flaw|pitfall|limitation|reproduc)"),
            ("hypothesis", r"(hypothes|research question|falsif|\baims?\b)"),
            ("review", r"(review|critic|finding|reviewer|feedback)")]
_TERM_Q = re.compile(r"\b(what is|what's|what are|define|meaning of|explain|difference between)\b", re.I)


def detect_intents(question: str) -> list[str]:
    q = question.lower()
    return [name for name, rx in _INTENTS if re.search(rx, q)]


def _glossary_terms(question: str) -> list[str]:
    if not _TERM_Q.search(question):
        return []
    q = question.lower()
    return [t for t in GLOSSARY if re.search(r"(?<![\w-])" + re.escape(t) + r"(?![\w-])", q)]


def _missing(intents: list[str], exps, calcs) -> list[str]:
    m: list[str] = []
    if not exps:
        return ["No experiment exists in this case yet, so there is nothing stored to analyse."]
    e = exps[0]
    kinds = {c["kind"] for c in calcs if c["experiment_id"] == e["id"]}
    latest = {}
    for c in calcs:
        if c["experiment_id"] == e["id"]:
            latest.setdefault(c["kind"], c)
    if "dose" in intents:
        if "in_vivo" not in kinds:
            m.append("No dose conversion is stored for this experiment.")
        elif not latest["in_vivo"]["results"].get("ref_max_mg_m2"):
            m.append("No reference value with a source was supplied, so no comparison with any dose limit was made.")
    if "dose_response" in intents:
        if "in_vitro" not in kinds:
            m.append("No dose-response analysis is stored for this experiment.")
        elif latest["in_vitro"]["results"].get("status") in ("not_identifiable", "failed"):
            m.append("A wider concentration range and more independent replicates would be needed for an estimate; the reasons are quoted above.")
    if "docking" in intents:
        if "docking" not in kinds:
            m.append("No docking-score evaluation is stored for this experiment.")
        elif latest["docking"]["results"].get("redock_rmsd") is None:
            m.append("No re-docking RMSD was supplied, so the protocol's validity is unknown.")
    if "stats" in intents and not (e.get("stats") or {}).get("n_per_group"):
        m.append("The statistical plan (n, test, comparisons) has not been entered.")
    if ("design" in intents or "hypothesis" in intents) and len((e.get("design") or "").strip()) < 80:
        m.append("The design text is very short; most design questions cannot be answered from it.")
    return m


def answer_offline(question: str, case: Mapping[str, Any], exps: Sequence[Mapping[str, Any]], calcs: Sequence[Mapping[str, Any]], evidence: Sequence[Evidence],
                   critiques: Sequence[Mapping[str, Any]] = ()) -> CopilotAnswer:
    flags = classify_request(question)
    if flags["clinical"]:
        return CopilotAnswer(CLINICAL_REFUSAL + "\n\n" + BANNER, [], "policy_clinical")
    if flags["citation"]:
        return CopilotAnswer(CITATION_REFUSAL + "\n\n" + BANNER, [], "policy_citation")
    intents = detect_intents(question)
    terms = _glossary_terms(question)
    if not intents and not terms:
        intents = ["summary"]
    chosen: list[Evidence] = []
    if "summary" in intents:
        chosen = [e for e in evidence if e.ref.startswith("calc#") or re.fullmatch(r"review#\d+", e.ref)][:8]
    else:
        wanted = set(intents)
        chosen = [e for e in evidence if e.tags & wanted][:8]
    lines = [f"**{SECTION_E}**"]
    if chosen:
        lines += [f"- [{e.ref}] {e.text}" for e in chosen]
    else:
        lines.append("- No stored record in your workspace is relevant to this question.")
    lines += ["", f"**{SECTION_G}**"]
    gen: list[str] = []
    for t in terms:
        gen.append(f"**{t}** — {GLOSSARY[t]}")
    for i in intents:
        gen += GENERAL.get(i, [])
    if "summary" in intents:
        gen.append("Ask about dose conversion, statistics, dose-response, docking, design/controls, your hypothesis, or the review findings, and I will separate what is stored from what is general.")
    lines += [f"- {g}" for g in dict.fromkeys(gen)] or ["- (none)"]
    lines += ["", f"**{SECTION_N}**"]
    miss = _missing(intents, list(exps), list(calcs))
    qs = [q for i in intents for q in _QUESTIONS.get(i, [])]
    lines += [f"- {x}" for x in miss] + [f"- Question for you: {q}" for q in dict.fromkeys(qs)] or ["- Nothing specific is missing for this question."]
    return CopilotAnswer("\n".join(lines) + "\n\n" + BANNER, [e.ref for e in chosen], "answer")


# ---------------------------------------------------------------------------
# LLM mode: prompt + verification
# ---------------------------------------------------------------------------
COPILOT_SYSTEM_V2 = (
    "You are a research co-pilot for an oncology research platform. Follow these rules strictly.\n"
    "1. Output exactly three sections with these headings: '" + SECTION_E + "', '" + SECTION_G + "', '" + SECTION_N + "'.\n"
    "2. In the Evidence section state ONLY facts present in the EVIDENCE list below, cite each with its reference in square brackets, e.g. [calc#12:in_vitro], and copy numbers exactly. "
    "Put verbatim quotations from the user's text inside « » characters. If no evidence is relevant, say so.\n"
    "3. The General section is general scientific knowledge. Mark it as general; do not attribute it to the user's data; do not cite papers.\n"
    "4. Never invent references, authors, DOIs, PMIDs, data or results. If asked for citations, decline and explain.\n"
    "5. Never give clinical, patient-specific, dosing, treatment or schedule recommendations; decline and offer an explanation of the arithmetic or assumptions instead.\n"
    "6. State uncertainty explicitly and distinguish missing information from confirmed errors. Do not claim any analysis is validated.\n"
    "7. Never suggest changing stored results silently; you cannot modify data.")


def build_llm_context(evidence: Sequence[Evidence]) -> str:
    return "EVIDENCE (the only facts about the user's project you may state):\n" + ("\n".join(f"[{e.ref}] {e.text}" for e in evidence) or "(no stored records)")


_REF_RE = re.compile(r"\[((?:exp|calc|review|note)#\d+(?::[\w\-]+)?)\]")
_QUOTE_RE = re.compile(r"«([^»]{6,500})»")
_NUM_RE = re.compile(r"(?<![\w#:.\-])-?\d+(?:\.\d+)?")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def _section(text: str, start_kw: str, end_kws: Sequence[str]) -> str:
    low = text.lower()
    i = low.find(start_kw.lower())
    if i < 0:
        return ""
    j = min([k for k in (low.find(e.lower(), i + len(start_kw)) for e in end_kws) if k >= 0] or [len(text)])
    return text[i:j]


def verify_llm_answer(answer: str, evidence: Sequence[Evidence], user_texts: Sequence[str] = ()) -> dict[str, Any]:
    """Automatic, limited checks. They detect some fabrication; they cannot prove an answer correct."""
    refs = {e.ref for e in evidence}
    corpus = _norm(" ".join([e.text for e in evidence] + list(user_texts)))
    cited = _REF_RE.findall(answer)
    unknown = sorted({r for r in cited if r not in refs})
    quotes = [{"quote": q, "found_verbatim": _norm(q) in corpus} for q in _QUOTE_RE.findall(answer)]
    low = answer.lower()
    sections = {"evidence": "evidence from your stored data" in low, "general": "general explanation" in low, "not_known": "not known" in low}
    ev_sec = _REF_RE.sub("", _section(answer, "evidence from your stored data", ["general explanation", "not known"]))
    corpus_nums = {float(n) for n in _NUM_RE.findall(" ".join([e.text for e in evidence] + list(user_texts)))}
    unmatched = sorted({n for n in _NUM_RE.findall(ev_sec) if float(n) not in corpus_nums})
    ok = all(sections.values()) and not unknown and all(q["found_verbatim"] for q in quotes) and not unmatched
    return {"ok": ok, "sections_present": sections, "refs_cited": len(cited), "unknown_refs": unknown, "quotes": quotes, "unmatched_numbers": unmatched}


def format_verification(v: Mapping[str, Any]) -> str:
    bits = []
    if not all(v["sections_present"].values()):
        bits.append("the required three-section structure is incomplete — treat every statement as unverified")
    if v["unknown_refs"]:
        bits.append("cites reference(s) that do not exist in your workspace: " + ", ".join(v["unknown_refs"]))
    bad = [q for q in v["quotes"] if not q["found_verbatim"]]
    if bad:
        bits.append(f"{len(bad)} of {len(v['quotes'])} «quoted» passage(s) not found verbatim in your data")
    if v["unmatched_numbers"]:
        bits.append("number(s) in the Evidence section that appear nowhere in your stored data: " + ", ".join(v["unmatched_numbers"][:8]))
    if not bits:
        return ("_Automatic check (limited): structure present, cited references exist, quoted passages and Evidence-section numbers match your stored data. "
                "This does not prove the explanation is correct._")
    return "> ⚠️ **Automatic check found problems — disregard the affected statements:** " + "; ".join(bits) + "."
