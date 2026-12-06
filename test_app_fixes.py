"""Regression tests for audit findings fixed in the running app (app.py).

app.py imports Streamlit/bcrypt at module level, which are not installed in every environment, so they are
replaced by lightweight stubs here. Only pure functions (no UI rendering) are exercised.
"""
import hashlib, importlib.util, os, sys, types, unittest
from unittest.mock import MagicMock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def load_app():
    """Import app.py with Streamlit/altair/bcrypt stubbed ONLY for the duration of the import.
    sys.modules is restored afterwards so stubs can never leak into other tests (a leaked bcrypt stub would
    let security tests 'pass' against a fake)."""
    saved = {n: sys.modules.get(n) for n in ("streamlit", "streamlit.components", "streamlit.components.v1", "altair")}
    st = MagicMock(); st.cache_data = st.cache_resource = lambda *a, **k: (lambda f: f) if not (a and callable(a[0])) else a[0]
    sys.modules.update({"streamlit": st, "streamlit.components": MagicMock(), "streamlit.components.v1": MagicMock(), "altair": MagicMock()})
    os.environ["ONCO_DB_PATH"] = os.path.join(os.environ.get("TMPDIR", "/tmp"), "regress_app.db")
    try:
        spec = importlib.util.spec_from_file_location("app_under_test", os.path.join(ROOT, os.environ.get("APP_FILE", "app.py")))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    finally:
        for n, mod in saved.items():
            if mod is None:
                sys.modules.pop(n, None)
            else:
                sys.modules[n] = mod
    return m


A = load_app()
EXP = {"hypothesis": "Drug X will reduce viability by 50 % in MCF-7 cells at 10 uM", "design": "x" * 120, "study_types": ["In vitro"]}


def findings(stats):
    rev = A.rule_based_review({**EXP, "stats": stats}, [])
    return [f["issue"] for f in rev["findings"]]


class TestS01TestNameMatching(unittest.TestCase):
    base = dict(n_per_group=8, n_groups=4, n_comparisons=1, alpha=0.05, replicate_type="Biological (independent animals / experiments)")

    def test_family_mapping_is_explicit(self):
        m = {"Student t-test": "student_t", "Welch t-test": "welch_t", "One-way ANOVA": "anova", "Two-way ANOVA": "anova",
             "Mann–Whitney / Kruskal–Wallis": "nonparametric", "Log-rank": "survival", "Other / unspecified": "other", None: "other"}
        for k, v in m.items():
            self.assertEqual(A.test_family(k), v, k)

    def test_multiple_t_tests_finding_only_for_t_tests(self):
        flag = lambda t: any("Multiple t-tests" in i for i in findings({**self.base, "test": t}))
        self.assertTrue(flag("Student t-test")); self.assertTrue(flag("Welch t-test"))
        for t in ("One-way ANOVA", "Two-way ANOVA", "Mann–Whitney / Kruskal–Wallis", "Other / unspecified", "Log-rank"):
            self.assertFalse(flag(t), t)   # legacy flagged Two-way ANOVA / Mann–Whitney / Other

    def test_parametric_assumption_note_not_applied_to_nonparametric(self):
        small = {**self.base, "n_per_group": 4}
        flag = lambda t: any("Parametric assumptions" in i for i in findings({**small, "test": t}))
        self.assertTrue(flag("Student t-test")); self.assertTrue(flag("One-way ANOVA"))
        self.assertFalse(flag("Mann–Whitney / Kruskal–Wallis")); self.assertFalse(flag("Other / unspecified"))


class TestS08HedWording(unittest.TestCase):
    def test_green_status_does_not_imply_safety(self):
        self.assertEqual(A.level_label("GREEN"), "NO FLAG RAISED")
        self.assertNotIn("LIMIT", A.level_label("GREEN"))

    def test_notice_present_and_in_report(self):
        self.assertIn("not a dosing instruction", A.HED_NOTICE)
        self.assertIn("cannot establish safety", A.HED_NOTICE)
        self.assertIn("contains no dose limits", A.HED_NOTICE)
        self.assertIn("supplied by you", A.HED_NOTICE)
        self.assertFalse(hasattr(A, "DRUG_REFERENCE") or hasattr(A, "compute_hed"))      # unverified built-in dose ceilings are gone
        h = A.HEDM.to_ui_result(A.HEDM.convert_dose("Mouse", 10, agent="Doxorubicin"))
        calc = {"id": 1, "experiment_id": 1, "kind": "in_vivo", "label": "l", "results": h, "created_at": "t"}
        exp = {"id": 1, "title": "T", "stats": {}, "study_types": [], "created_at": "t"}
        rep = A.build_report_data({"full_name": "U", "institution": ""}, {"name": "C", "case_type": "x", "status": "Active", "created_at": "t", "updated_at": "t"},
                                  [exp], [calc], [], [], [], False)
        self.assertTrue(any(b[0] == "alert" and b[2] == A.HED_NOTICE for b in A.report_blocks(rep)))


class TestS09DockingDroppedRows(unittest.TestCase):
    def test_incomplete_rows_reported(self):
        r = A.evaluate_docking([{"ligand": "A", "dg": -8.0}, {"ligand": "B", "dg": float("nan")}, {"ligand": "", "dg": -7.0}])
        self.assertEqual(r["n"], 1)
        self.assertTrue(any("2 row(s) were not evaluated" in f["msg"] for f in r["flags"]))

    def test_fully_blank_rows_are_not_counted_as_dropped(self):
        r = A.evaluate_docking([{"ligand": "A", "dg": -8.0}, {"ligand": "", "dg": float("nan")}])
        self.assertFalse(any("not evaluated" in f["msg"] for f in r["flags"]))


class TestPowerMatchesCohenTables(unittest.TestCase):
    def test_required_n(self):  # Cohen (1988), two-sided alpha=.05, power=.80
        self.assertEqual([A.required_n(d, 0.8, 0.05) for d in (0.5, 0.8, 1.0)], [64, 26, 17])


if __name__ == "__main__":
    unittest.main()
