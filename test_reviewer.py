"""Tests for modules.ai_reviewer.reviewer. All experiment texts below are SYNTHETIC test inputs, not research data."""
import copy, os, sys, unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from modules.ai_reviewer import reviewer as R  # noqa: E402
from modules.statistics.power import required_n, ttest_power  # noqa: E402

GOOD_DESIGN = ("MCF-7 and non-malignant MCF-10A cells (STR authenticated, mycoplasma negative, passage 5-12) were treated with compound X "
               "in a 10-point dilution series; DMSO (0.1 %) vehicle control and cisplatin positive control were run in parallel. Viability was measured by MTT "
               "in three independent experiments (biological replicates), each in technical triplicate. Analysis in GraphPad Prism 10. Limitations include a single cancer model.")
HYP = "Compound X will reduce viability of MCF-7 cells by at least 50 % at 10 µM relative to vehicle after 72 h."
STATS = dict(n_per_group=3, n_groups=2, n_comparisons=1, alpha=0.05, test="Welch t-test", correction="None",
             replicate_type="Biological (independent animals / experiments)", power_target=0.8)


def exp(**kw):
    base = dict(title="T", cancer_type="Breast cancer", model_system="MCF-7", hypothesis=HYP, design=GOOD_DESIGN, study_types=["In vitro"], stats=dict(STATS))
    base.update(kw); return base


def review(e, facts=None):
    return R.review_from_facts(e, facts or {"in_vitro": None, "in_vivo": None, "docking": None})


def titles(sr, **flt):
    return [f["title"] for f in sr.result["findings"] if all(f[k] == v for k, v in flt.items())]


class TestIntegrityRules(unittest.TestCase):
    def sample(self):
        e = exp(hypothesis="Compound X cures breast cancer in patients and binds strongly to EGFR at 50 µM.", design="n = 8 mice per group, no randomisation. Previous studies have shown efficacy.",
                study_types=["In vitro", "In vivo", "Molecular docking"], stats={**STATS, "n_per_group": 3, "test": "Student t-test", "n_groups": 4, "n_comparisons": 6, "replicate_type": "Technical (wells / same preparation)"})
        facts = {"in_vitro": {"status": "ok", "kind": "IC50", "unit": "µM", "ic50": 4.0, "conc_min": 0.01, "conc_max": 30.0, "messages": [], "level": "GREEN", "n_missing_removed": 0},
                 "in_vivo": {"drug": "X", "species": "Mouse", "animal_dose_mg_kg": 25.0, "level": "GREEN", "flags": [], "modality": "Small molecule"},
                 "docking": {"n": 3, "n_weak": 1, "best_dg": -8.0, "redock_rmsd": None, "messages": []}}
        return e, facts

    def test_every_text_quote_is_verbatim_and_offsets_match(self):
        e, facts = self.sample(); sr = review(e, facts)
        n = 0
        for f in sr.result["findings"]:
            for ev in f["evidence"]:
                if ev["kind"] == "text":
                    n += 1
                    src = {"hypothesis": e["hypothesis"], "design": e["design"], "model_system": e["model_system"], "title": e["title"]}[ev["field"]]
                    self.assertEqual(src[ev["start"]:ev["end"]][:200], ev["quote"])
        self.assertGreater(n, 3)

    def test_builder_rejects_fabricated_quote_and_critical_missing_information(self):
        b = R._Builder({"hypothesis": "abc", "design": "", "model_system": "", "title": ""})
        with self.assertRaises(ValueError):
            b.add("Study design", "Major", "observation", "t", "e", "r", [{"kind": "text", "field": "hypothesis", "start": 0, "end": 3, "quote": "xyz"}], "text_pattern", "low", "u")
        with self.assertRaises(ValueError):
            b.add("Study design", "Critical", "missing_information", "t", "e", "r", [], "absence_of_pattern", "low", "u")

    def test_missing_information_is_never_critical_and_every_finding_is_complete(self):
        for e in (exp(), exp(design="short"), exp(hypothesis=""), self.sample()[0]):
            sr = review(e)
            for f in sr.result["findings"]:
                if f["type"] == "missing_information":
                    self.assertNotEqual(f["severity"], "Critical")
                for key in ("id", "dimension", "severity", "type", "title", "explanation", "recommendation", "evidence", "basis", "confidence", "uncertainty", "decision"):
                    self.assertIn(key, f); self.assertTrue(f[key] not in (None, "") or key == "evidence")
                self.assertTrue(f["evidence"], f["title"])
                self.assertIn(f["severity"], R.SEVERITIES); self.assertIn(f["confidence"], ("high", "moderate", "low"))
                self.assertEqual(f["decision"], "pending")

    def test_no_score_anywhere(self):
        sr = review(exp()); legacy = R.to_legacy_review(sr)
        self.assertIsNone(sr.result["score"]); self.assertIsNone(legacy["score"]); self.assertIn("No quality score", sr.result["score_statement"])
        self.assertIn("unvalidated", legacy["verdict"])

    def test_input_is_not_mutated_and_result_is_deterministic(self):
        e, facts = self.sample(); e0, f0 = copy.deepcopy(e), copy.deepcopy(facts)
        a, b = review(e, facts), review(e, facts)
        self.assertEqual((e, facts), (e0, f0))
        self.assertEqual(a.result, b.result); self.assertEqual(a.input_checksum, b.input_checksum)
        self.assertEqual([f["id"] for f in a.result["findings"]], [f"F-{i:03d}" for i in range(1, len(a.result["findings"]) + 1)])
        self.assertNotEqual(a.input_checksum, review(exp(hypothesis=HYP + " again")).input_checksum)

    def test_twelve_dimensions_with_non_adequacy_statement(self):
        sr = review(exp())
        self.assertEqual([c["dimension"] for c in sr.result["dimension_coverage"]], R.DIMENSIONS); self.assertEqual(len(R.DIMENSIONS), 12)
        self.assertTrue(any("does not mean adequate" in c["status"] for c in sr.result["dimension_coverage"]))
        self.assertTrue(any("does not mean the work is adequate" in l for l in sr.limitations))


class TestMissingVersusConfirmed(unittest.TestCase):
    def test_empty_design_is_missing_information_not_an_error(self):
        sr = review(exp(design=""))
        f = [x for x in sr.result["findings"] if x["title"].startswith("Experimental design description")][0]
        self.assertEqual((f["type"], f["severity"]), ("missing_information", "Major"))

    def test_declared_n_below_three_is_a_confirmed_critical_issue(self):
        f = [x for x in review(exp(stats={**STATS, "n_per_group": 2})).result["findings"] if "cannot support inferential" in x["title"]][0]
        self.assertEqual((f["type"], f["severity"], f["basis"]), ("confirmed_issue", "Critical", "declared_input"))

    def test_technical_replicates_declared_is_critical(self):
        sr = review(exp(stats={**STATS, "replicate_type": "Technical (wells / same preparation)"}))
        self.assertTrue(any("pseudo-replication" in t for t in titles(sr, severity="Critical")))

    def test_mentioning_controls_is_only_an_observation_with_adequacy_disclaimer(self):
        sr = review(exp())
        obs = [f for f in sr.result["findings"] if f["type"] == "observation" and "control" in f["title"].lower()]
        self.assertTrue(obs)
        for f in obs:
            self.assertEqual(f["severity"], "Informational"); self.assertIn("adequacy", f["title"] + f["explanation"])
        self.assertFalse([f for f in sr.result["findings"] if "control" in f["title"].lower() and f["type"] == "missing_information"])

    def test_absent_control_wording_is_flagged_as_missing_with_uncertainty(self):
        sr = review(exp(hypothesis="Compound X will reduce viability of MCF-7 cells by at least 50 % at 10 µM after 72 h.", design="Cells were treated with compound X for 72 h and viability was measured by MTT assay in independent experiments. " * 2))
        f = [x for x in sr.result["findings"] if x["title"].startswith("Negative / vehicle control")][0]
        self.assertEqual(f["type"], "missing_information"); self.assertIn("described elsewhere", f["uncertainty"])


class TestStatisticalFamilies(unittest.TestCase):
    base = {**STATS, "n_groups": 4, "n_per_group": 4}

    def test_multiple_t_tests_only_for_t_tests(self):
        flag = lambda t: any("t-test is declared for" in x for x in titles(review(exp(stats={**self.base, "test": t}))))
        self.assertTrue(flag("Student t-test")); self.assertTrue(flag("Welch t-test"))
        for t in ("One-way ANOVA", "Two-way ANOVA", "Mann–Whitney / Kruskal–Wallis", "Other / unspecified", "Log-rank"):
            self.assertFalse(flag(t), t)

    def test_power_is_computed_only_for_two_sample_t_tests(self):
        s = {**STATS, "n_per_group": 4, "mean_ctrl": 100.0, "mean_trt": 80.0, "sd": 15.0, "test": "Welch t-test"}
        t = titles(review(exp(stats=s)))
        self.assertTrue(any("power" in x.lower() and "Severely" in x for x in t))
        for fam in ("One-way ANOVA", "Mann–Whitney / Kruskal–Wallis"):
            sr = review(exp(stats={**s, "test": fam}))
            self.assertFalse(any("underpowered" in x.lower() for x in titles(sr)))
            self.assertIn("Power not computed for the declared test", titles(sr))

    def test_power_numbers_match_the_power_module(self):
        s = {**STATS, "n_per_group": 8, "mean_ctrl": 100.0, "mean_trt": 85.0, "sd": 15.0, "test": "Student t-test"}
        f = [x for x in review(exp(stats=s)).result["findings"] if "power" in x["title"].lower()][0]
        d = 15.0 / 15.0; pw = ttest_power(d, 8, 0.05); nreq = required_n(d, 0.8, 0.05)
        self.assertIn(f"{pw * 100:.0f} %", f["title"]); self.assertIn(str(nreq), f["recommendation"] + " ".join(e.get("note", "") for e in f["evidence"]))

    def test_power_module_matches_cohen_tables(self):
        self.assertEqual([required_n(d, 0.8, 0.05) for d in (0.5, 0.8, 1.0)], [64, 26, 17])
        self.assertGreaterEqual(ttest_power(1.0, 17), 0.8); self.assertLess(ttest_power(1.0, 16), 0.8)

    def test_p_inconsistency_only_for_t_tests_and_uses_computed_p(self):
        s = {**STATS, "n_per_group": 10, "mean_ctrl": 100.0, "mean_trt": 99.0, "sd": 20.0, "p_reported": 0.001, "test": "Student t-test"}
        self.assertTrue(any("inconsistent with the summary statistics" in x for x in titles(review(exp(stats=s)))))
        self.assertFalse(any("inconsistent with the summary statistics" in x for x in titles(review(exp(stats={**s, "test": "Mann–Whitney / Kruskal–Wallis"})))))

    def test_multiplicity_and_one_sided(self):
        t = titles(review(exp(stats={**STATS, "n_comparisons": 5, "one_sided": True})))
        self.assertTrue(any("5 comparisons without multiplicity" in x for x in t)); self.assertIn("One-sided test declared", t)
        self.assertFalse(any("multiplicity" in x for x in titles(review(exp(stats={**STATS, "n_comparisons": 5, "correction": "Holm"})))))


class TestCrossFieldAndCalculations(unittest.TestCase):
    IV = {"status": "ok", "kind": "IC50", "unit": "µM", "ic50": 4.0, "conc_min": 0.01, "conc_max": 30.0, "messages": [], "level": "GREEN", "n_missing_removed": 0}

    def test_hypothesis_dose_outside_tested_range(self):
        sr = review(exp(hypothesis="Compound X will reduce viability of MCF-7 cells by at least 50 % at 100 µM relative to vehicle."), {"in_vitro": self.IV, "in_vivo": None, "docking": None})
        f = [x for x in sr.result["findings"] if "outside the concentration range" in x["title"]][0]
        self.assertEqual((f["type"], f["severity"]), ("confirmed_issue", "Major")); self.assertEqual(f["evidence"][0]["quote"], "100 µM")
        ok = review(exp(), {"in_vitro": self.IV, "in_vivo": None, "docking": None})   # 10 µM is inside 0.01-30
        self.assertFalse(any("outside the concentration range" in x for x in titles(ok)))

    def test_unit_conversion_in_range_check(self):
        iv = {**self.IV, "unit": "nM", "conc_min": 10.0, "conc_max": 30000.0}          # 0.01-30 µM expressed in nM
        e = exp(hypothesis="Compound X will reduce viability of MCF-7 cells by at least 50 % at 10 µM relative to vehicle.")
        self.assertFalse(any("outside the concentration range" in x for x in titles(review(e, {"in_vitro": iv, "in_vivo": None, "docking": None}))))

    def test_not_identifiable_result_becomes_major_finding_with_calc_evidence(self):
        iv = {**self.IV, "status": "not_identifiable", "ic50": None, "messages": ["Saturated model: 4 observations for 4 free parameters"]}
        f = [x for x in review(exp(), {"in_vitro": iv, "in_vivo": None, "docking": None}).result["findings"] if "could not be estimated" in x["title"]][0]
        self.assertEqual((f["severity"], f["basis"]), ("Major", "computed")); self.assertIn("Saturated", f["evidence"][0]["note"])

    def test_n_mismatch_between_text_and_plan(self):
        e = exp(design=GOOD_DESIGN + " Each group had n = 8 samples.")
        f = [x for x in review(e).result["findings"] if "statistical plan has n = 3" in x["title"]][0]
        self.assertEqual(f["evidence"][0]["quote"].lower().replace(" ", ""), "n=8")

    def test_modality_text_mismatch(self):
        sr = review(exp(design=GOOD_DESIGN + " Xenograft studies in mice followed."))
        self.assertTrue(any("'In vivo' is not selected" in x for x in titles(sr)))

    def test_hed_guardrail_uses_cautious_wording(self):
        facts = {"in_vitro": None, "docking": None, "in_vivo": {"drug": "Doxorubicin", "species": "Mouse", "animal_dose_mg_kg": 50.0, "level": "RED", "modality": "Small molecule",
                                                                "flags": [{"level": "RED", "msg": "HED exceeds reference"}]}}
        f = [x for x in review(exp(study_types=["In vitro", "In vivo"]), facts).result["findings"] if x["title"] == "Dose-conversion guardrail raised"][0]
        self.assertIn("not a clinical safety judgement", f["explanation"]); self.assertIn("user", f["uncertainty"])

    def test_docking_claim_and_missing_validation(self):
        e = exp(hypothesis="Compound X binds strongly to EGFR and will reduce viability of MCF-7 cells by 50 % at 10 µM.", study_types=["In vitro", "Molecular docking"])
        facts = {"in_vitro": None, "in_vivo": None, "docking": {"n": 2, "n_weak": 0, "best_dg": -9.0, "redock_rmsd": None, "messages": []}}
        t = titles(review(e, facts)); self.assertIn("Affinity/binding claim rests on docking alone", t)
        self.assertIn("No re-docking / decoy validation of the docking protocol", t)

    def test_overreach_clinical_and_citation_rules(self):
        t = titles(review(exp(hypothesis="Compound X cures breast cancer in patients and proves a new mechanism of action in all cases.")))
        self.assertTrue(any("over-reaching wording: 'cure" in x for x in t)); self.assertIn("Clinical/human claim without patient-derived or clinical data", t)
        cited = review(exp(design=GOOD_DESIGN + " As previously shown (doi:10.1000/xyz123), efficacy was observed."))
        self.assertFalse(any("without a visible citation" in x for x in titles(cited)))
        uncited = review(exp(design=GOOD_DESIGN + " Previous studies have shown strong efficacy."))
        self.assertTrue(any("without a visible citation" in x for x in titles(uncited)))
        for sr in (cited, uncited): self.assertIn("No citation was verified", titles(sr))   # always stated


class TestRegressionsFoundByInspection(unittest.TestCase):
    def test_overreach_in_design_text_is_flagged_with_its_own_quote(self):
        sr = review(exp(design=GOOD_DESIGN + " These results will prove the compound is a cure."))
        f = [x for x in sr.result["findings"] if x["title"].startswith("Absolute or over-reaching")]
        self.assertTrue(f); self.assertEqual({e["field"] for x in f for e in x["evidence"]}, {"design"})

    def test_every_evidence_string_names_its_source(self):
        e = exp(design="n = 8 " + GOOD_DESIGN, stats={**STATS, "p_reported": 0.049, "replicate_type": "Technical (wells)"})
        for f in review(e).result["findings"]:
            for ev in f["evidence"]:
                s = R.evidence_to_str(ev)
                self.assertTrue(("(in " in s) or s.startswith("computed [") or s.split(":")[0] in ("stats", "stats.p_reported", "stats.n_per_group", "stats.replicate_type",
                    "stats.n_comparisons/correction", "stats.test/n_groups", "stats.test/n_per_group", "stats.one_sided", "stats.outliers_removed", "stats.alpha", "stats.test",
                    "calculations", "design", "hypothesis", "study_types", "review", "stats"), s)


class TestQuoteVerification(unittest.TestCase):
    def test_verify_quotes(self):
        src = "Compound X was added  to the cells\nfor 72 hours."
        res = R.verify_quotes("The text says «Compound X was added to the cells» but also «We injected mice daily».", src)
        self.assertEqual([(r["quote"], r["found_verbatim"]) for r in res], [("Compound X was added to the cells", True), ("We injected mice daily", False)])
        self.assertEqual(R.verify_quotes("no quotes here", src), [])


class TestResultContract(unittest.TestCase):
    def test_scientific_result_fields(self):
        sr = review(exp()); d = sr.to_dict()
        self.assertEqual(d["module"], "ai_reviewer"); self.assertEqual(d["algorithm_version"], R.REVIEWER_VERSION)
        self.assertTrue(d["limitations"] and d["references"])
        import json; json.loads(sr.to_json())
        legacy = R.to_legacy_review(sr)
        for f in legacy["findings"]:
            self.assertIn(f["severity"], {"CRITICAL", "MAJOR", "MODERATE", "MINOR", "INFORMATIONAL"})


if __name__ == "__main__":
    unittest.main()
