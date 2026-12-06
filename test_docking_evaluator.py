"""Tests for modules.docking_evaluator. Ligand names/scores below are SYNTHETIC test inputs, not docking results."""
import copy, math, os, sys, unittest
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from core.exceptions import ValidationError  # noqa: E402
from modules.docking_evaluator import evaluator as E  # noqa: E402

ROWS = [{"ligand": "L1", "score": -9.3, "heavy_atoms": 33}, {"ligand": "L2", "score": -9.0, "heavy_atoms": 30}, {"ligand": "L3", "score": -7.4, "heavy_atoms": 28},
        {"ligand": "L4", "score": -5.4, "heavy_atoms": 24}]


class TestRankingAndMetrics(unittest.TestCase):
    def test_order_groups_and_hand_computed_metrics(self):
        r = E.evaluate_docking_scores(ROWS)
        t = r.result["table"]
        self.assertEqual([x["ligand"] for x in t], ["L1", "L2", "L3", "L4"])
        # |-9.3 - -9.0| = 0.3 < 1.0 -> same group; -7.4 differs from group anchor -9.3 by 1.9 -> new; -5.4 differs from -7.4 by 2.0 -> new
        self.assertEqual([x["rank_group"] for x in t], [1, 1, 2, 3])
        self.assertAlmostEqual(t[0]["ligand_efficiency"], 9.3 / 33, places=12)             # LE = -score / heavy atoms (hand computed)
        self.assertAlmostEqual(t[1]["delta_to_best"], 0.3, places=12)
        self.assertEqual([x["meets_threshold"] for x in t], [True, True, True, False])      # threshold -6.0
        self.assertEqual((r.result["best_ligand"], r.result["n_not_meeting_threshold"]), ("L1", 1))
        self.assertTrue(any("top 2 ligands are within" in w for w in r.warnings))

    def test_chaining_does_not_merge_groups_transitively(self):
        rows = [{"ligand": f"L{i}", "score": -9.0 + 0.6 * i} for i in range(4)]          # -9.0,-8.4,-7.8,-7.2 : steps of 0.6
        g = [x["rank_group"] for x in E.evaluate_docking_scores(rows, score_resolution=1.0).result["table"]]
        self.assertEqual(g, [1, 1, 2, 2])                                                  # anchor-based, not chained into one group
        self.assertEqual([x["rank_group"] for x in E.evaluate_docking_scores(rows, score_resolution=0).result["table"]], [1, 2, 3, 4])

    def test_ki_equivalent_is_absent_by_default_and_labelled_when_requested(self):
        r = E.evaluate_docking_scores(ROWS)
        self.assertTrue(all("ki_equivalent_nM" not in x for x in r.result["table"]))
        k = E.evaluate_docking_scores(ROWS, include_ki_conversion=True).result["table"][1]["ki_equivalent_nM"]
        self.assertAlmostEqual(k, math.exp(-9.0 / (0.001987204 * 298.15)) * 1e9, delta=1e-6 * k)
        self.assertAlmostEqual(k, 253, delta=3)                                            # exp(-15.19) ~ 2.53e-7 M
        self.assertIn("CONVERSION OF THE SCORE", r.result["definitions"]["ki_equivalent_nM"])

    def test_direction_convention_is_user_controlled(self):
        rows = [{"ligand": "A", "score": 50.0, "heavy_atoms": 30}, {"ligand": "B", "score": 80.0, "heavy_atoms": 30}, {"ligand": "C", "score": 20.0}]
        r = E.evaluate_docking_scores(rows, score_name="fitness", score_unit="a.u.", more_negative_is_better=False, weak_threshold=40.0, score_resolution=5.0)
        t = r.result["table"]
        self.assertEqual([x["ligand"] for x in t], ["B", "A", "C"])                       # higher is better
        self.assertEqual([x["meets_threshold"] for x in t], [True, True, False])
        self.assertTrue(all(x["ligand_efficiency"] is None for x in t))                   # LE not defined for this convention

    def test_non_kcal_unit_has_no_le_or_ki(self):
        r = E.evaluate_docking_scores(ROWS, score_unit="a.u.", include_ki_conversion=True)
        self.assertTrue(all(x["ligand_efficiency"] is None and "ki_equivalent_nM" not in x for x in r.result["table"]))


class TestDataHandling(unittest.TestCase):
    def test_dropped_rows_are_reported_with_reasons_never_silent(self):
        rows = [{"ligand": "A", "score": -8.0}, {"ligand": "B", "score": float("nan")}, {"ligand": "", "score": -7.0}, {"ligand": "D", "score": "abc"},
                {"ligand": "", "score": None}]                                              # last row is fully blank: not data, not counted
        r = E.evaluate_docking_scores(rows)
        self.assertEqual((r.result["n_evaluated"], r.result["n_dropped"]), (1, 3))
        reasons = {d["row"]: d["reason"] for d in r.result["dropped_rows"]}
        self.assertEqual(reasons, {2: "score missing", 3: "ligand name missing", 4: "score 'abc' is not numeric"})
        self.assertTrue(any("3 row(s) were not evaluated" in w for w in r.warnings)); self.assertEqual(r.status, "ok_with_warnings")

    def test_validation_errors(self):
        for bad in ([], [{"ligand": "", "score": None}], [{"ligand": "A", "score": None}]):
            with self.assertRaises(ValidationError): E.evaluate_docking_scores(bad)
        with self.assertRaises(ValidationError): E.evaluate_docking_scores([{"ligand": "A", "score": float("inf")}])
        with self.assertRaises(ValidationError): E.evaluate_docking_scores(ROWS, score_resolution=-1)

    def test_duplicates_positive_and_implausible_scores_warned_not_altered(self):
        rows = [{"ligand": "A", "score": -8.0}, {"ligand": "A", "score": -7.0}, {"ligand": "P", "score": 2.0}, {"ligand": "Z", "score": -25.0}]
        r = E.evaluate_docking_scores(rows)
        self.assertEqual(r.result["n_evaluated"], 4)                                         # duplicates kept as separate rows
        txt = " ".join(r.warnings)
        for needle in ("Duplicate ligand names", "Non-negative scores", "implausible"): self.assertIn(needle, txt)

    def test_input_not_mutated_deterministic_and_checksum(self):
        rows = copy.deepcopy(ROWS); a, b = E.evaluate_docking_scores(rows), E.evaluate_docking_scores(rows)
        self.assertEqual(rows, ROWS); self.assertEqual(a.result, b.result); self.assertEqual(a.input_checksum, b.input_checksum)
        self.assertNotEqual(a.input_checksum, E.evaluate_docking_scores(rows, weak_threshold=-7.0).input_checksum)   # parameters are part of the input identity


class TestValidationChecks(unittest.TestCase):
    def status(self, r, name): return {c.name: c.status for c in r.quality_checks}[name]

    def test_redocking_statuses(self):
        self.assertEqual(self.status(E.evaluate_docking_scores(ROWS), "redocking_validation"), "not_tested")
        self.assertEqual(self.status(E.evaluate_docking_scores(ROWS, redock_rmsd=1.5), "redocking_validation"), "passed")
        bad = E.evaluate_docking_scores(ROWS, redock_rmsd=2.5)
        self.assertEqual(self.status(bad, "redocking_validation"), "failed"); self.assertTrue(any("failed the usual" in w for w in bad.warnings))

    def test_no_affinity_or_activity_claims(self):
        r = E.evaluate_docking_scores(ROWS)
        self.assertTrue(any("NOT measured binding affinities" in l for l in r.limitations))
        self.assertIn("do not demonstrate activity or selectivity", r.result["interpretation"])
        self.assertNotIn("ki", " ".join(r.result.keys()).lower()); self.assertEqual(r.module, "docking_evaluator")
        self.assertIn("No statistical uncertainty", r.uncertainty["note"])


class TestCsvImport(unittest.TestCase):
    def test_delimiters_aliases_bom_and_bad_cells(self):
        for text in ("ligand,score,heavy_atoms\nA,-8.1,30\nB,-7.2,28\n", "\ufeffName;Affinity;HA\nA;-8,1;30\nB;-7,2;28\n", "compound\tdocking_score\nA\t-8.1\nB\t-7.2\n"):
            rows, w = E.parse_docking_csv(text)
            self.assertEqual([r["ligand"] for r in rows], ["A", "B"]); self.assertAlmostEqual(rows[0]["score"], -8.1); self.assertEqual(w, [])
        rows, w = E.parse_docking_csv("ligand,score\nA,-8.1\nB,n/a\n")
        self.assertIsNone(rows[1]["score"]); self.assertTrue(any("Line 3" in x and "not numeric" in x for x in w))
        r = E.evaluate_docking_scores(rows); self.assertEqual(r.result["n_dropped"], 1)       # parse -> evaluate keeps the paper trail

    def test_structural_errors(self):
        for bad, msg in (("", "empty"), ("ligand,score\n", "header row and at least one"), ("foo,bar\n1,2\n", "Missing required column"), ("ligand\nA\n", "Missing required column")):
            with self.subTest(bad=bad), self.assertRaises(ValidationError) as cm: E.parse_docking_csv(bad)
            self.assertIn(msg, str(cm.exception))


class TestUiAdapter(unittest.TestCase):
    def test_shape_and_honest_wording(self):
        u = E.to_ui_result(E.evaluate_docking_scores(ROWS, target="T", redock_rmsd=2.5))
        for k in ("target", "table", "n", "n_weak", "best", "best_dg", "flags", "level", "status", "analysis_id", "scientific"): self.assertIn(k, u)
        self.assertEqual(u["level"], "RED"); self.assertEqual(u["n_weak"], 1)
        self.assertTrue(all(t["ki_nm"] is None for t in u["table"]))
        self.assertEqual(u["table"][3]["class"], "Below threshold (heuristic)")
        self.assertTrue(any("not measured affinities" in f["msg"] for f in u["flags"]))


if __name__ == "__main__":
    unittest.main()
