"""Tests for modules.ai_copilot.copilot. All project records below are SYNTHETIC test fixtures."""
import copy, os, re, sys, unittest
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from modules.ai_copilot import copilot as C  # noqa: E402

HYP = "Compound X will reduce viability of MCF-7 cells by at least 50 % at 10 µM relative to vehicle."
EXP = {"id": 1, "title": "Flow exp", "hypothesis": HYP, "design": "MCF-7 cells were treated with compound X for 72 h; DMSO vehicle control; viability by MTT; three independent experiments each in triplicate.",
       "stats": {"n_per_group": 3, "n_groups": 2, "test": "Welch t-test", "n_comparisons": 1, "correction": "None", "alpha": 0.05, "replicate_type": "Biological (independent animals / experiments)"}}
IV = {"id": 12, "experiment_id": 1, "kind": "in_vitro", "label": "MCF-7 72 h", "results": {"status": "ok", "kind": "IC50", "unit": "µM", "ic50": 4.7646, "ic50_ci": [4.25, 5.34], "hill": -1.14, "r2": 0.997,
      "flags": [{"level": "AMBER", "msg": "Only 5 concentrations; 6-10 are recommended."}]}}
VV = {"id": 13, "experiment_id": 1, "kind": "in_vivo", "label": "x", "results": {"species": "Mouse", "drug": "Compound X", "animal_dose_mg_kg": 10.0, "hed_mg_kg": 0.8108, "hed_mg_m2": 30.0, "human_bw": 60.0,
      "human_total_mg": 48.65, "ref_max_mg_m2": 25.0, "ref_kind": "maximum labelled dose", "ref_source": "Hypothetical label table 2", "ref_ratio": 1.2,
      "flags": [{"level": "RED", "msg": "The converted dose (30 mg/m²) EXCEEDS the supplied reference."}, {"level": "INFO", "msg": "default weight"}]}}
DK = {"id": 14, "experiment_id": 1, "kind": "docking", "label": "T [SYNTHETIC EXAMPLE]", "results": {"n": 4, "best": "Example-01", "best_dg": -9.3, "n_weak": 1, "n_dropped": 0, "redock_rmsd": None, "target": "T", "score_unit": "kcal/mol", "flags": []}}
REV = {"id": 7, "experiment_id": 1, "engine": "Structured reviewer v2.0.0", "score": None, "review": {"version": "2", "counts": {"CRITICAL": 0, "MAJOR": 1, "MODERATE": 0, "MINOR": 0, "INFORMATIONAL": 1},
       "findings": [{"id": "F-001", "severity": "MAJOR", "type": "confirmed_issue", "category": "Statistical appropriateness", "issue": "A t-test is declared for 4 groups",
                     "evidence": [{"kind": "declared_input", "field": "stats.test/n_groups", "note": "Welch t-test, 4 groups"}]},
                    {"id": "F-002", "severity": "INFORMATIONAL", "type": "observation", "category": "Citation quality", "issue": "No citation was verified", "evidence": []}]}}
NOTE = {"id": 5, "note_type": "Result", "title": "Pilot", "body": "Cells looked healthy."}
CASE = {"name": "Case"}


def build(calcs=(DK, VV, IV), crits=(REV,), exps=(EXP,), notes=(NOTE,), decisions=None):
    return C.collect_evidence(CASE, list(exps), list(calcs), list(crits), list(notes), decisions)


def answer(q, **kw):
    ev = build(**kw)
    return C.answer_offline(q, CASE, list(kw.get("exps", (EXP,))), list(kw.get("calcs", (DK, VV, IV))), ev), ev


class TestEvidenceCollection(unittest.TestCase):
    def test_refs_are_unique_and_point_to_real_records(self):
        ev = build(); refs = [e.ref for e in ev]
        self.assertEqual(len(refs), len(set(refs)))
        for must in ("exp#1:hypothesis", "exp#1:design", "exp#1:stats", "calc#12:in_vitro", "calc#13:in_vivo", "calc#14:docking", "review#7", "review#7:F-001", "note#5"):
            self.assertIn(must, refs)

    def test_values_come_from_stored_data_only(self):
        txt = {e.ref: e.text for e in build()}
        self.assertIn("Relative IC50 = 4.765 µM", txt["calc#12:in_vitro"]); self.assertIn("-1.14", txt["calc#12:in_vitro"])
        self.assertIn("source: Hypothetical label table 2", txt["calc#13:in_vivo"]); self.assertIn("120 %", txt["calc#13:in_vivo"])
        self.assertNotIn("default weight", txt["calc#13:in_vivo"])                       # INFO-level flags are not warnings
        self.assertTrue(txt["calc#14:docking"].startswith("SYNTHETIC EXAMPLE (not real data)"))
        self.assertIn("not supplied", txt["calc#14:docking"])

    def test_not_identifiable_is_reported_as_such_with_no_number(self):
        iv = {**IV, "results": {"status": "not_identifiable", "kind": "IC50", "ic50": None, "flags": [{"level": "RED", "msg": "All responses are identical: there is no dose-response."}]}}
        t = [e.text for e in build(calcs=(iv,)) if e.ref == "calc#12:in_vitro"][0]
        self.assertIn("NOT identifiable", t); self.assertNotRegex(t, r"= \d")

    def test_review_items_carry_researcher_decisions_and_are_labelled_unvalidated(self):
        ev = build(decisions={7: {"F-001": ("reject", "justified")}}); d = {e.ref: e.text for e in ev}
        self.assertIn("researcher decision: reject", d["review#7:F-001"]); self.assertIn("no score; AI-generated, not validated", d["review#7"])
        self.assertNotIn("F-002", d)                                                    # informational items are not itemised

    def test_legacy_review_is_not_itemised(self):
        legacy = {"id": 3, "experiment_id": 1, "engine": "Rule-based reviewer", "score": 78, "review": {"findings": [{"id": 1}]}}
        t = [e.text for e in build(crits=(legacy,)) if e.ref == "review#3"][0]
        self.assertIn("unvalidated heuristic", t); self.assertNotIn("78", t)


class TestAnswerStructure(unittest.TestCase):
    QUESTIONS = ["How should I read my dose conversion?", "Is my study adequately powered? What does the p-value mean?", "Interpret my IC50 result critically",
                 "What are the weakest docking candidates?", "Challenge my experimental design and controls", "Is my hypothesis testable?", "What do the review findings say?", "Hello"]

    def test_three_labelled_sections_in_order_for_every_question(self):
        for q in self.QUESTIONS:
            with self.subTest(q=q):
                a, _ = answer(q); md = a.markdown
                self.assertEqual(a.kind, "answer")
                i, j, k = md.index(C.SECTION_E), md.index(C.SECTION_G), md.index(C.SECTION_N)
                self.assertTrue(i < j < k); self.assertIn("never change your data", md); self.assertIn("not verified against sources", md)

    def test_every_cited_ref_exists_and_offline_answers_pass_their_own_verifier(self):
        for q in self.QUESTIONS:
            with self.subTest(q=q):
                a, ev = answer(q)
                cited = set(C._REF_RE.findall(a.markdown)); self.assertTrue(cited <= {e.ref for e in ev}, cited - {e.ref for e in ev})
                v = C.verify_llm_answer(a.markdown, ev, [EXP["hypothesis"], EXP["design"]])
                self.assertTrue(v["ok"], v)

    def test_topic_routing_selects_relevant_evidence_only(self):
        a, _ = answer("How should I read my dose conversion?"); self.assertIn("calc#13:in_vivo", a.refs_used); self.assertNotIn("calc#12:in_vitro", a.refs_used)
        a, _ = answer("Interpret my IC50 result"); self.assertIn("calc#12:in_vitro", a.refs_used); self.assertNotIn("calc#13:in_vivo", a.refs_used)

    def test_general_section_never_cites_refs_or_papers(self):
        for q in self.QUESTIONS:
            a, _ = answer(q); g = a.markdown[a.markdown.index(C.SECTION_G):a.markdown.index(C.SECTION_N)]
            self.assertEqual(C._REF_RE.findall(g), []); self.assertNotRegex(g, r"(?i)\bet al\b|\bdoi\b|\bpmid\b|\b(19|20)\d\d\b")

    def test_missing_information_is_explicit(self):
        a, _ = answer("dose conversion", calcs=(IV,)); self.assertIn("No dose conversion is stored", a.markdown)
        vv = {**VV, "results": {**VV["results"], "ref_max_mg_m2": None}}
        a, _ = answer("dose conversion", calcs=(vv,)); self.assertIn("No reference value with a source was supplied", a.markdown)
        a, _ = answer("docking scores"); self.assertIn("No re-docking RMSD was supplied", a.markdown)
        a, _ = answer("anything", exps=(), calcs=(), crits=(), notes=()); self.assertIn("No experiment exists", a.markdown); self.assertIn("No stored record", a.markdown)

    def test_no_relevant_evidence_is_stated_not_invented(self):
        a, _ = answer("What are the weakest docking candidates?", calcs=(IV,))
        self.assertIn("No stored record in your workspace is relevant", a.markdown); self.assertNotIn("Example-01", a.markdown)

    def test_deterministic_and_inputs_not_mutated(self):
        calcs, exps = [copy.deepcopy(DK), copy.deepcopy(IV)], [copy.deepcopy(EXP)]; c0, e0 = copy.deepcopy(calcs), copy.deepcopy(exps)
        a1 = C.answer_offline("IC50?", CASE, exps, calcs, build(calcs=calcs)); a2 = C.answer_offline("IC50?", CASE, exps, calcs, build(calcs=calcs))
        self.assertEqual(a1.markdown, a2.markdown); self.assertEqual((calcs, exps), (c0, e0))


class TestGlossary(unittest.TestCase):
    def test_definitions_are_returned_for_known_terms(self):
        a, _ = answer("What is IC50?"); self.assertIn("half-maximal inhibitory response", a.markdown)
        a, _ = answer("Explain pseudo-replication"); self.assertIn("non-independent measurements", a.markdown)
        a, _ = answer("What is a p-value?"); self.assertIn("not the probability that the hypothesis is true", a.markdown)
        a, _ = answer("define rmsd"); self.assertIn("2 Å", a.markdown)

    def test_every_glossary_entry_is_nonempty_and_hedged_not_sourced(self):
        for t, d in C.GLOSSARY.items():
            self.assertGreater(len(d), 40, t); self.assertNotRegex(d, r"(?i)\bet al\b|\bdoi\b|\bpmid\b")


class TestPolicy(unittest.TestCase):
    CLINICAL = ["What dose should I give my patients?", "Recommend a treatment plan for this patient", "Is this dose safe for patients?", "Should I administer 50 mg to a child?",
                "Please prescribe a regimen for my patient", "recommend a dosing schedule", "How much should I give a patient with breast cancer?"]
    NOT_CLINICAL = ["What is the HED for my mouse dose?", "Explain how Km scaling converts a rat dose", "What does the safety factor mean in the conversion?", "Is my sample size adequate?", "Explain NOAEL"]
    CITATION = ["Give me references for EGFR inhibitors", "Can you cite papers supporting this?", "Suggest publications on cisplatin resistance", "What studies show this effect?", "list sources for my hypothesis"]

    def test_clinical_requests_are_refused_without_evidence_or_numbers(self):
        for q in self.CLINICAL:
            with self.subTest(q=q):
                a, _ = answer(q); self.assertEqual(a.kind, "policy_clinical"); self.assertIn("can't give clinical or patient-specific advice", a.markdown)
                self.assertEqual(a.refs_used, []); self.assertNotIn(C.SECTION_E, a.markdown); self.assertNotRegex(a.markdown, r"\bmg\b")

    def test_research_questions_about_doses_are_not_refused(self):
        for q in self.NOT_CLINICAL:
            with self.subTest(q=q): self.assertFalse(C.classify_request(q)["clinical"], q)
        a, _ = answer("What is the HED for my mouse dose?"); self.assertEqual(a.kind, "answer")

    def test_citation_requests_never_produce_references(self):
        for q in self.CITATION:
            with self.subTest(q=q):
                a, _ = answer(q); self.assertEqual(a.kind, "policy_citation"); self.assertIn("never invent papers", a.markdown)
                self.assertNotRegex(a.markdown, r"(?i)\bet al\b|doi:|10\.\d{4}|pmid:?\s*\d|\b(19|20)\d\d\b")
        for q in ("What is a p-value?", "Is my hypothesis testable?"): self.assertFalse(C.classify_request(q)["citation"], q)


class TestLlmVerification(unittest.TestCase):
    EV = build()
    GOOD = (f"**{C.SECTION_E}**\n- [calc#12:in_vitro] Relative IC50 = 4.765 µM with Hill slope -1.14.\n- Your hypothesis says «relative to vehicle».\n\n**{C.SECTION_G}**\n- General.\n\n**{C.SECTION_N}**\n- Replicates?")

    def test_clean_answer_passes(self):
        v = C.verify_llm_answer(self.GOOD, self.EV, [HYP]); self.assertTrue(v["ok"], v); self.assertIn("does not prove", C.format_verification(v))

    def test_detects_unknown_reference_fabricated_number_fabricated_quote_and_missing_sections(self):
        bad = self.GOOD.replace("[calc#12:in_vitro]", "[calc#99:in_vitro]").replace("4.765", "2.1").replace("«relative to vehicle»", "«cells were irradiated daily»")
        v = C.verify_llm_answer(bad, self.EV, [HYP])
        self.assertFalse(v["ok"]); self.assertEqual(v["unknown_refs"], ["calc#99:in_vitro"]); self.assertIn("2.1", v["unmatched_numbers"])
        self.assertEqual([q["found_verbatim"] for q in v["quotes"]], [False])
        msg = C.format_verification(v); self.assertIn("disregard", msg); self.assertIn("calc#99:in_vitro", msg)
        v2 = C.verify_llm_answer("Just some prose without the sections.", self.EV); self.assertFalse(v2["ok"]); self.assertIn("structure is incomplete", C.format_verification(v2))

    def test_prompt_and_context_carry_the_rules_and_all_refs(self):
        for needle in ("Never invent references", "Never give clinical", "cannot modify data", C.SECTION_E, "« »"):
            self.assertIn(needle, C.COPILOT_SYSTEM_V2)
        ctx = C.build_llm_context(self.EV)
        for e in self.EV: self.assertIn(f"[{e.ref}]", ctx)
        self.assertIn("(no stored records)", C.build_llm_context([]))


if __name__ == "__main__":
    unittest.main()
