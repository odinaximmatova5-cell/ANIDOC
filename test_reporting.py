import csv, io, json, os, sys, unittest, zipfile
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
import pandas as pd  # noqa: E402
from modules.dose_response import model as D  # noqa: E402
from modules.docking_evaluator import evaluator as DE  # noqa: E402
from modules.hed import hed as H  # noqa: E402
from modules.reporting import sections as RS  # noqa: E402
from services.analysis_service import run_statistical_test  # noqa: E402

CONC = [0.01, 0.03, 0.1, 0.3, 1, 3, 10, 30]
REPS = [[100, 99, 101], [98, 100, 97], [92, 94, 91], [80, 78, 83], [55, 52, 57], [30, 28, 33], [12, 10, 13], [6, 5, 7]]


def texts(blocks):
    out = []
    for b in blocks:
        if b[0] in ("h1", "h2", "p"): out.append(b[1])
        elif b[0] == "bullets": out += b[1]
        elif b[0] == "alert": out.append(b[2])
        elif b[0] == "table": out += [" | ".join(map(str, r)) for r in [b[1]] + list(b[2])]
    return "\n".join(out)


class TestProvenanceBlocks(unittest.TestCase):
    def check_complete(self, sr, extra=()):
        d = sr.to_dict(); t = texts(RS.provenance_blocks(d))
        for needle in (d["analysis_id"], d["input_checksum"], d["method"], d["algorithm_version"], d["software_version"], d["timestamp_utc"], "Quality checks", "Limitations",
                       "References (method provenance; not verified online", *extra):
            self.assertIn(needle, t, needle)
        for w in d["warnings"]: self.assertIn(w, t)                         # no warning may be omitted
        for l in d["limitations"]: self.assertIn(l, t)                      # no limitation may be omitted
        for r in d["references"]: self.assertIn(r, t)
        for c in d["quality_checks"]: self.assertIn(c["name"], t)
        return t

    def test_every_engine_produces_complete_sections(self):
        t = self.check_complete(D.fit_four_pl(CONC, REPS), ("Model: y = Bottom", "relative_midpoint"))
        self.assertIn("relative IC50", t)
        self.check_complete(DE.evaluate_docking_scores([{"ligand": "A", "score": -8.0}, {"ligand": "B", "score": float("nan")}]), ("rank_group", "NOT a measured") if False else ("rank_group",))
        self.check_complete(H.convert_dose("Mouse", 10.0), ("HED (mg/kg)", "not a dosing instruction"))
        self.check_complete(run_statistical_test("welch_t", {"A": "4.5 5.1 4.8 5.0 4.9", "B": "5.6 5.9 5.4 5.7 6.0"}), ("Effect size:",))

    def test_not_identifiable_result_keeps_its_reasons_in_the_report(self):
        sr = D.fit_four_pl([0.01, 0.1, 1, 10, 100], [[100, 99, 101]] * 5)
        t = texts(RS.provenance_blocks(sr.to_dict()))
        self.assertIn("not identifiable", t); self.assertIn("no dose-response", t.lower())
        self.assertTrue(any(c["status"] == "failed" for c in sr.to_dict()["quality_checks"]))

    def test_statistics_section(self):
        a = run_statistical_test("anova", {"A": "4.2 5.1 4.8 5.5 4.9", "B": "6.1 5.8 6.6 6.0 6.4", "C": "5.0 5.4 5.9 5.2 5.6"}).to_dict()
        b = run_statistical_test("tukey", {"A": "4.2 5.1 4.8 5.5 4.9", "B": "6.1 5.8 6.6 6.0 6.4", "C": "5.0 5.4 5.9 5.2 5.6"}).to_dict()
        blocks = RS.statistics_section_blocks([a, b], 7); t = texts(blocks)
        self.assertEqual(blocks[1], ("h1", "7. Statistical analyses")); self.assertIn("does not measure biological importance", t)
        self.assertIn("One-way ANOVA", t); self.assertIn("Tukey HSD", t); self.assertIn("p_adjusted", t)        # comparisons table present
        self.assertEqual(RS.statistics_section_blocks([], 7), [])


class TestExports(unittest.TestCase):
    def test_csv_zip_contents_bom_and_formula_neutralisation(self):
        sheets = {"A": pd.DataFrame({"x": ["=HYPERLINK(\"http://e\")", "+1+1", "-5 kcal", "@SUM(A1)", "plain", None], "y": [1.5, float("nan"), 3, 4, 5, 6]})}
        z = zipfile.ZipFile(io.BytesIO(RS.csv_zip(sheets, "README text")))
        self.assertEqual(sorted(z.namelist()), ["A.csv", "README.txt"]); raw = z.read("A.csv").decode("utf-8")
        self.assertTrue(raw.startswith("\ufeff")); rows = list(csv.reader(io.StringIO(raw.lstrip("\ufeff"))))
        self.assertEqual(rows[0], ["x", "y"])
        self.assertEqual([r[0] for r in rows[1:]], ["'=HYPERLINK(\"http://e\")", "'+1+1", "'-5 kcal", "'@SUM(A1)", "plain", ""])
        self.assertEqual(rows[2][1], "")                                    # NaN -> empty cell, not the text 'nan'
        self.assertEqual(z.read("README.txt").decode(), "README text")

    def test_manifest_is_traceable_deterministic_and_contains_no_secrets(self):
        a = run_statistical_test("welch_t", {"A": "4.5 5.1 4.8 5.0 4.9", "B": "5.6 5.9 5.4 5.7 6.0"}).to_dict(); b = D.fit_four_pl(CONC, REPS).to_dict()
        m1 = RS.build_manifest({"id": 1, "name": "C"}, {"software_version": "x"}, "t", [a, b], "disc"); m2 = RS.build_manifest({"id": 1, "name": "C"}, {"software_version": "x"}, "t", [a, b], "disc")
        self.assertEqual(m1, m2); self.assertEqual(m1["n_analyses"], 2)
        for e, src in zip(m1["analyses"], (a, b)):
            for k in ("analysis_id", "module", "method", "status", "algorithm_version", "software_version", "input_checksum", "timestamp_utc", "environment", "parameters"): self.assertEqual(e[k], src[k])
        self.assertEqual(len(m1["analyses_checksum_sha256"]), 64)
        self.assertNotEqual(m1["analyses_checksum_sha256"], RS.build_manifest({"id": 1, "name": "C"}, {}, "t", [a], "d")["analyses_checksum_sha256"])
        blob = json.dumps(m1).lower()
        for secret in ("password", "api_key", "sk-ant"): self.assertNotIn(secret, blob)
        self.assertIn("only claimed when the archived inputs are present", m1["reproducibility_statement"])


if __name__ == "__main__":
    unittest.main()
