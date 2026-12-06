"""UI flow tests against a FAKE Streamlit (widgets return defaults or values pre-set in session_state).

LIMITATION: this exercises application logic, DB writes and rendering code paths, NOT real Streamlit rendering
or browser behaviour. Stubs are installed only while app.py is imported (sys.modules is restored afterwards).
"""
import hashlib, importlib.util, os, secrets, sys, tempfile, time, types, unittest
from unittest.mock import MagicMock

import numpy as np
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)


class Rerun(Exception):
    pass


class SS(dict):
    __getattr__ = dict.get
    def __setattr__(self, k, v): self[k] = v


class Ctx:
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def __getattr__(self, n): return getattr(FAKE, n)


class Fake:
    column_config = types.SimpleNamespace(NumberColumn=lambda *a, **k: None, TextColumn=lambda *a, **k: None)

    def __init__(self): self.session_state = SS(); self.sidebar = Ctx(); self.press = set(); self.errors = []
    def __getattr__(self, name):
        if name == "error":
            return lambda m, *a, **k: self.errors.append(str(m))
        return lambda *a, **k: None
    def cache_resource(self, *a, **k): return (lambda f: f) if not (a and callable(a[0])) else a[0]
    cache_data = cache_resource
    def _kv(self, key, default): return self.session_state[key] if key is not None and key in self.session_state else default
    def text_input(self, label, value="", key=None, **k): return self._kv(key, value)
    text_area = text_input
    def number_input(self, label, min_value=None, max_value=None, value=None, step=None, key=None, **k):
        return self._kv(key, value if value is not None else (min_value if min_value is not None else 0))
    def selectbox(self, label, options, index=0, key=None, **k):
        options = list(options); v = self.session_state.get(key) if key else None
        return v if (v is not None and v in options) else (options[index] if options else None)
    def multiselect(self, label, options, default=None, **k): return list(default or [])
    def radio(self, label, options, index=0, key=None, **k): return self._kv(key, list(options)[index])
    def checkbox(self, label, value=False, key=None, **k): return self._kv(key, value)
    toggle = checkbox
    def slider(self, label, mn=0, mx=1, value=0, *a, key=None, **k): return self._kv(key, value)
    def button(self, label, key=None, **k): return (key in self.press) or (label in self.press)
    def form_submit_button(self, label, **k): return label in self.press
    def download_button(self, *a, **k): return False
    def columns(self, spec, **k): return [Ctx() for _ in range(len(spec) if isinstance(spec, (list, tuple)) else int(spec))]
    def tabs(self, labels): return [Ctx() for _ in labels]
    def container(self, *a, **k): return Ctx()
    expander = form = spinner = chat_message = container
    def data_editor(self, df, **k): return df
    def chat_input(self, *a, **k): return None
    def file_uploader(self, *a, **k): return None
    def rerun(self): raise Rerun()


FAKE = Fake()


def load_app():
    names = ("streamlit", "streamlit.components", "streamlit.components.v1", "altair")
    saved = {n: sys.modules.get(n) for n in names}
    comp, v1 = types.ModuleType("streamlit.components"), types.ModuleType("streamlit.components.v1")
    v1.html = lambda *a, **k: None; comp.v1 = v1; FAKE.components = comp
    sys.modules.update({"streamlit": FAKE, "streamlit.components": comp, "streamlit.components.v1": v1, "altair": MagicMock()})
    try:
        spec = importlib.util.spec_from_file_location("app_flows", os.path.join(ROOT, "app.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    finally:
        for n, mod in saved.items():
            sys.modules.pop(n, None) if mod is None else sys.modules.__setitem__(n, mod)
    return m


class TestUiFlows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["ONCO_DB_PATH"] = os.path.join(cls.tmp.name, "flows.db"); os.environ["ONCO_BACKUP_DIR"] = os.path.join(cls.tmp.name, "bk")
        from core import security as _S
        def _h(pw): salt = secrets.token_hex(8); return f"fake${salt}${hashlib.sha256((salt + pw).encode()).hexdigest()}".encode()
        def _v(pw, h): _, salt, dig = bytes(h).decode().split("$"); return hashlib.sha256((salt + pw).encode()).hexdigest() == dig
        _S.set_password_backend_for_tests(_h, _v)      # TEST DOUBLE for hashing; auth/lockout/audit logic under test is the real code
        cls.A = load_app(); A = cls.A; A.init_db()
        ok, _ = A.register_user("dana", "Dana D", "", "Lab", "Str0ngPassw0rd!", "Str0ngPassw0rd!"); assert ok
        cls.user, _ = A.authenticate("dana", "Str0ngPassw0rd!")
        cls.cid = A.create_case(cls.user["id"], "Flow case", "Research project", "Breast cancer", "")
        cls.eid = A.save_experiment(cls.user["id"], cls.cid, None, "Flow exp", "Breast cancer", "MCF-7",
                                    "Compound X will reduce viability of MCF-7 cells by at least 50 % at 10 uM", "design " * 30, ["In vitro"],
                                    dict(n_per_group=3, n_groups=2, n_comparisons=1, alpha=0.05, test="Welch t-test", correction="None",
                                         replicate_type="Biological (independent animals / experiments)", power_target=0.8))
        FAKE.session_state.clear(); FAKE.session_state.update({"user": cls.user, "active_case_id": cls.cid, f"exp_sel_{cls.cid}": cls.eid})

    @classmethod
    def tearDownClass(cls):
        from core import security as _S
        _S.reset_password_backend(); cls.tmp.cleanup()

    def run_main(self, *press):
        FAKE.press = set(press); FAKE.errors.clear()
        try: self.A.main()
        except Rerun: pass
        finally: FAKE.press = set()

    def test_01_all_tabs_render(self):
        self.run_main(); self.assertEqual(FAKE.errors, [])

    def test_02_new_engine_result_is_stored_with_provenance_and_archived(self):
        A = self.A; FAKE.session_state[f"iv_ex_{self.eid}"] = True     # synthetic example loaded on request
        self.run_main(f"iv_run_{self.eid}")
        row = A.list_calculations(self.user["id"], self.cid, self.eid, "in_vitro")[0]; c = row["results"]
        self.assertTrue(row["label"].endswith("[SYNTHETIC EXAMPLE]")); self.assertTrue(row["inputs"]["synthetic_example"])   # example can never pass as data
        self.assertEqual(c["status"], "ok"); self.assertIn("scientific", c)
        self.assertEqual(len(c["scientific"]["input_checksum"]), 64)
        with A.core_connect(A.DB_PATH) as conn:
            row = conn.execute("SELECT module,status,validation_status FROM analyses").fetchone()
            self.assertEqual(tuple(row), ("dose_response", "ok", "not_validated"))
            self.assertGreaterEqual(conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], 1)

    def test_03_new_engine_agrees_with_independent_legacy_fitter_on_example_data(self):
        A = self.A
        df = A.default_iv_df(); conc, reps = A.parse_iv_table(df, False, 0.0)
        legacy = A.fit_dose_response(conc, reps, "IC50", "µM", False)["ic50"]
        new = A.fit_four_pl(conc, reps).result["relative_midpoint"]
        self.assertAlmostEqual(new / legacy, 1.0, delta=1e-3)   # two independently written fitters, same optimum

    def test_04_flat_data_is_not_identifiable_through_the_ui(self):
        A = self.A; orig = A.default_iv_df
        FAKE.session_state[f"iv_ex_{self.eid}"] = True
        A.default_iv_df = lambda: pd.DataFrame({"Concentration": [0, 0.01, 0.1, 1, 10, 100], "Rep 1": [100, 100, 99, 101, 100, 100],
                                                "Rep 2": [99, 101, 100, 99, 100, 101], "Rep 3": [101, 99, 100, 100, 99, 100], "Rep 4": [np.nan] * 6}).astype(float)
        try: self.run_main(f"iv_run_{self.eid}")
        finally: A.default_iv_df = orig
        c = A.list_calculations(self.user["id"], self.cid, self.eid, "in_vitro")[0]["results"]
        self.assertEqual(c["status"], "not_identifiable"); self.assertIsNone(c["ic50"]); self.assertEqual(c["level"], "RED")

    def test_05_statistics_tab_runs_archives_rejects_bad_input_and_reproduces(self):
        A, cid = self.A, self.cid
        ss = FAKE.session_state
        ss.update({f"st_key_{cid}": "welch_t", f"st_{cid}_welch_t_0": "4.5 5.1 4.8 5.0 4.9 5.3", f"st_{cid}_welch_t_1": "5.6 5.9 5.4 5.7 6.0 5.8"})
        self.run_main(f"st_run_{cid}")
        last = ss[f"last_stat_{cid}"]; self.assertEqual(last["method"], "Independent two-sample Welch's t-test")
        ss[f"st_{cid}_welch_t_1"] = "5.6 abc 5.4"; self.run_main(f"st_run_{cid}")
        self.assertNotIn(f"last_stat_{cid}", ss); self.assertTrue(any("abc" in e for e in FAKE.errors))
        with A.core_connect(A.DB_PATH) as conn:
            sid = [i for i in A.AnalysisRepository(conn).list(self.user["id"], cid) if i["module"] == "statistics"][0]["id"]
            stored = A.AnalysisRepository(conn).get(self.user["id"], sid); ds = A.DatasetRepository(conn).get(self.user["id"], stored["dataset_id"])
        self.assertTrue(A.compare_with_stored(stored["full_result"], A.rerun_statistical(ds["content"]))["reproduced"])
        ss[f"rr_{cid}"] = sid; self.run_main(f"rrb_{cid}"); self.assertEqual(FAKE.errors, [])

    def test_06_exports_and_review_handle_new_result_shape(self):
        A = self.A; u, cid = self.user, self.cid
        rep = A.build_report_data(u, A.get_case(u["id"], cid), A.list_experiments(u["id"], cid), A.list_calculations(u["id"], cid),
                                  A.list_critiques(u["id"], cid), [], [], False)
        for fn in (A.build_docx, A.build_pdf, A.build_xlsx): self.assertGreater(len(fn(rep)), 5000)
        rv = A.rule_based_review(A.get_experiment(u["id"], self.eid), A.list_calculations(u["id"], cid, self.eid))
        self.assertTrue(any(f["category"] == "Dose-response analysis" for f in rv["findings"]))

    def test_07_validation_center_wiring_and_persistence(self):
        A, cid = self.A, self.cid
        # data checks run for real against this case's archived analyses/datasets
        self.run_main(f"vc_data_{cid}")
        with A.core_connect(A.DB_PATH) as conn:
            rows = conn.execute("SELECT status FROM validation_records WHERE case_id=?", (cid,)).fetchall()
            self.assertTrue(rows and all(r[0] in A.VC.STATUSES for r in rows))
            self.assertIn("passed", {r[0] for r in rows})                      # the archived stats/dose-response analyses re-run identically
        # suite run is stubbed here (the real runner is covered in test_validation_center.py)
        orig = A.VC.run_test_suites
        A.VC.run_test_suites = lambda root: [A.VC.ValidationRecord("A. Software", "stub", "not_tested", "stubbed in this UI test")]
        try:
            self.run_main(f"vc_suites_{cid}")
        finally:
            A.VC.run_test_suites = orig
        self.assertEqual(FAKE.errors, [])
        with A.core_connect(A.DB_PATH) as conn:
            self.assertEqual(conn.execute("SELECT status FROM validation_records WHERE name='stub'").fetchone()[0], "not_tested")

    def test_08_structured_review_decisions_reports_and_reproducibility(self):
        A, cid, eid, uid = self.A, self.cid, self.eid, self.user["id"]
        self.run_main(f"rv_rule_{eid}")
        k = A.list_critiques(uid, cid, eid)[0]
        self.assertEqual(k["review"]["version"], "2"); self.assertIsNone(k["score"]); self.assertIn("no score", k["verdict"].lower())
        self.assertTrue(k["review"]["findings"] and all(f["decision"] == "pending" for f in k["review"]["findings"]))
        with A.core_connect(A.DB_PATH) as conn:
            self.assertIn("ai_reviewer", [r[0] for r in conn.execute("SELECT module FROM analyses")])
        # researcher rejects the first finding and accepts the second: persisted, nothing applied automatically
        f1, f2 = k["review"]["findings"][0]["id"], k["review"]["findings"][1]["id"]
        FAKE.session_state.update({f"dec_{k['id']}_{f1}": "reject", f"decn_{k['id']}_{f1}": "n is justified in the supplement",
                                   f"dec_{k['id']}_{f2}": "accept"})
        self.run_main()
        with A.core_connect(A.DB_PATH) as conn:
            self.assertEqual(A.ReviewDecisionRepository(conn).get_map(uid, k["id"]),
                             {f1: ("reject", "n is justified in the supplement"), f2: ("accept", "")})
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='review_decision'").fetchone()[0], 2)
        self.assertEqual(A.get_experiment(uid, eid)["hypothesis"], A.list_experiments(uid, cid)[0]["hypothesis"])   # experiment text untouched
        # reports carry decisions, quoted evidence, limitations, and no score
        crits = A.list_critiques(uid, cid, eid)
        with A.core_connect(A.DB_PATH) as conn:
            dm = A.ReviewDecisionRepository(conn).get_map(uid, crits[0]["id"])
        for f in crits[0]["review"]["findings"]:
            f["decision"], f["decision_note"] = dm.get(f["id"], ("pending", ""))
        rep = A.build_report_data(self.user, A.get_case(uid, cid), A.list_experiments(uid, cid), A.list_calculations(uid, cid), crits, [], [], False)
        txt = " ".join(str(b) for b in A.report_blocks(rep))
        self.assertIn("REJECTED by researcher", txt); self.assertIn("ACCEPTED by researcher", txt); self.assertIn("not a validated assessment", txt)
        self.assertNotIn("/100", " ".join(rep["executive"]))
        for fn in (A.build_docx, A.build_pdf, A.build_xlsx): self.assertGreater(len(fn(rep)), 5000)
        # archived review re-runs identically in the Validation Center
        with A.core_connect(A.DB_PATH) as conn:
            recs = [r for r in A.VC.check_reproducibility(conn, uid, cid) if r.name.startswith("ai_reviewer")]
        self.assertTrue(recs and all(r.status == "passed" for r in recs), [(r.name, r.status, r.detail) for r in recs])

    def test_09_session_timeout_logout_and_audit_trail(self):
        A, uid = self.A, self.user["id"]; ss = FAKE.session_state
        # active session: activity timestamp is refreshed on every interaction
        self.run_main(); self.assertIn("_last_active", ss); self.assertEqual(ss["user"]["id"], uid)
        # idle longer than the policy -> signed out on the next interaction, audited, flash shown, workspace data kept
        ss["_last_active"] = time.time() - (A.SESSION_POLICY.idle_timeout_minutes * 60 + 5)
        self.run_main()
        self.assertNotIn("user", ss)
        with A.core_connect(A.DB_PATH) as conn:
            acts = [r[0] for r in conn.execute("SELECT action FROM audit_log WHERE user_id=?", (uid,))]
            self.assertIn("session_timeout", acts); self.assertEqual(conn.execute("SELECT COUNT(*) FROM cases WHERE user_id=?", (uid,)).fetchone()[0], 1)
        # sign back in through the app wrappers (core.authentication), then sign out explicitly
        user, msg = A.authenticate("dana", "Str0ngPassw0rd!"); self.assertEqual(msg, "ok")
        ss.update({"user": user, "active_case_id": self.cid, f"exp_sel_{self.cid}": self.eid}); self.run_main("Sign out")
        self.assertNotIn("user", ss)
        with A.core_connect(A.DB_PATH) as conn:
            acts = [r[0] for r in conn.execute("SELECT action FROM audit_log WHERE user_id=?", (uid,))]
        for a in ("register", "login_success", "logout", "session_timeout"): self.assertIn(a, acts)
        self.assertEqual(A.authenticate("dana", "wrong-password-1")[1], "Invalid username or password.")
        ss.update({"user": user, "active_case_id": self.cid, f"exp_sel_{self.cid}": self.eid})   # restore for any later tests

    def test_10_delete_actions_are_audited(self):
        A, uid = self.A, self.user["id"]; ss = FAKE.session_state
        e2 = A.save_experiment(uid, self.cid, None, "To delete", "Breast cancer", "x", "h", "d", ["In vitro"], {})
        ss.update({"user": self.user, "active_case_id": self.cid, f"exp_sel_{self.cid}": e2, f"delchk_{e2}": True, "_last_active": time.time()})
        self.run_main(f"delbtn_{e2}")
        with A.core_connect(A.DB_PATH) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='delete_experiment' AND entity_id=?", (str(e2),)).fetchone()[0], 1)
        self.assertIsNone(A.get_experiment(uid, e2))

    def test_11_uploads_are_validated_before_use(self):
        A = self.A
        class Up:
            def __init__(self, name, data): self.name, self._d = name, data
            def getvalue(self): return self._d
        good = b"ATOM      1  N   ALA A   1      11.104   6.134  -6.504  1.00  0.00           N\n"
        self.assertIn("ATOM", A._decode_upload(Up("x.pdb", good), "pdb")); self.assertEqual(FAKE.errors, [])
        for name, data, kind in (("x.exe", good, "pdb"), ("x.pdb", good + b"\x00", "pdb"), ("x.pdb", b"not a structure", "pdb"), ("x.sdf", b"", "ligand")):
            FAKE.errors.clear()
            self.assertIsNone(A._decode_upload(Up(name, data), kind)); self.assertEqual(len(FAKE.errors), 1, name)

    def test_12_blank_tables_do_not_fabricate_results(self):
        A, uid, cid, eid = self.A, self.user["id"], self.cid, self.eid
        FAKE.session_state.update({"user": self.user, "active_case_id": cid, f"exp_sel_{cid}": eid, "_last_active": time.time()})
        FAKE.session_state.pop(f"iv_ex_{eid}", None); FAKE.session_state.pop(f"dk_ex_{eid}", None)
        FAKE.session_state.pop("_pending_exp", None)      # test_10's delete queued 'select New experiment'; that is correct app behaviour
        n_calc = len(A.list_calculations(uid, cid, eid))
        self.run_main(f"iv_run_{eid}")                                        # blank in-vitro table
        self.assertTrue(FAKE.errors); self.assertEqual(len(A.list_calculations(uid, cid, eid)), n_calc)
        self.run_main(f"dk_save_{eid}")                                       # blank docking table: nothing to save
        self.assertEqual(len(A.list_calculations(uid, cid, eid, "docking")), 0)

    def test_13_docking_example_label_csv_import_archive_and_rerun(self):
        A, uid, cid, eid = self.A, self.user["id"], self.cid, self.eid; ss = FAKE.session_state
        ss.update({"user": self.user, "active_case_id": cid, f"exp_sel_{cid}": eid, "_last_active": time.time()}); ss.pop("_pending_exp", None)
        # (a) synthetic example is labelled and archived as such
        ss[f"dk_ex_{eid}"] = True; ss[f"dk_ver_{eid}"] = 1
        self.run_main(f"dk_save_{eid}")
        row = A.list_calculations(uid, cid, eid, "docking")[0]
        self.assertTrue(row["label"].endswith("[SYNTHETIC EXAMPLE]")); self.assertTrue(row["inputs"]["synthetic_example"])
        self.assertEqual(row["results"]["status"], "ok_with_warnings")        # no re-docking RMSD supplied -> warning, never silent
        # (b) CSV import with a bad row: bad row is reported, not dropped silently
        ss.pop(f"dk_ex_{eid}"); ss[f"dk_paste_{eid}_1"] = "ligand,score,heavy_atoms\nA,-8.1,30\nB,n/a,28\nC,-6.2,25\n"
        self.run_main(f"dk_import_{eid}")
        self.assertEqual([r["ligand"] for r in ss[f"dk_rows_{eid}"]], ["A", "B", "C"]); self.assertEqual(ss[f"dk_ver_{eid}"], 2)
        self.run_main(f"dk_save_{eid}")
        r2 = A.list_calculations(uid, cid, eid, "docking")[0]
        self.assertFalse(r2["inputs"]["synthetic_example"]); self.assertEqual((r2["results"]["n"], r2["results"]["n_dropped"]), (2, 1))
        self.assertTrue(any("not evaluated" in f["msg"] for f in r2["results"]["flags"]))
        # (c) archived docking analyses re-run identically; Ki is not shown unless requested
        self.assertTrue(all(t["ki_nm"] is None for t in r2["results"]["table"]))
        with A.core_connect(A.DB_PATH) as conn:
            recs = [r for r in A.VC.check_reproducibility(conn, uid, cid) if r.name.startswith("docking_evaluator")]
        self.assertEqual(len(recs), 2); self.assertTrue(all(r.status == "passed" for r in recs), [(r.name, r.status, r.detail) for r in recs])
        # (d) reports/exports accept the new docking shape
        rep = A.build_report_data(self.user, A.get_case(uid, cid), A.list_experiments(uid, cid), A.list_calculations(uid, cid), A.list_critiques(uid, cid), [], [], False)
        txt = " ".join(str(b) for b in A.report_blocks(rep)); self.assertIn("Status vs threshold", txt)
        for fn in (A.build_docx, A.build_pdf, A.build_xlsx): self.assertGreater(len(fn(rep)), 5000)

    def test_14_hed_flow_requires_user_dose_cites_references_archives_and_reruns(self):
        A, uid, cid, eid = self.A, self.user["id"], self.cid, self.eid; ss = FAKE.session_state
        ss.update({"user": self.user, "active_case_id": cid, f"exp_sel_{cid}": eid, "_last_active": time.time()}); ss.pop("_pending_exp", None)
        n0 = len(A.list_calculations(uid, cid, eid, "in_vivo"))
        self.run_main(f"vv_save_{eid}")                                                 # no dose entered -> nothing to save, nothing pre-filled
        self.assertEqual(len(A.list_calculations(uid, cid, eid, "in_vivo")), n0)
        # dose + a reference WITHOUT a source -> no comparison is made (and the user is told)
        ss.update({f"vv_dose_{eid}": 10.0, f"vv_dn_{eid}": "Compound X", f"vv_ref_{eid}": 25.0, f"vv_refs_{eid}": ""})
        self.run_main(f"vv_save_{eid}")
        r = A.list_calculations(uid, cid, eid, "in_vivo")[0]["results"]
        self.assertIsNone(r["ref_max_mg_m2"]); self.assertAlmostEqual(r["hed_mg_kg"], 10 * 3 / 37, places=9)
        self.assertFalse(any("EXCEEDS" in f["msg"] for f in r["flags"]))
        # with a source -> comparison recorded with the source, warning raised, archived and re-run identically
        ss[f"vv_refs_{eid}"] = "Hypothetical label table 2, used for this test only"
        self.run_main(f"vv_save_{eid}")
        r2 = A.list_calculations(uid, cid, eid, "in_vivo")[0]["results"]
        self.assertEqual(r2["ref_source"], "Hypothetical label table 2, used for this test only"); self.assertEqual(r2["level"], "RED")   # 30 mg/m2 vs 25 supplied
        self.assertTrue(any("EXCEEDS" in f["msg"] and "Hypothetical label" in f["msg"] for f in r2["flags"]))
        with A.core_connect(A.DB_PATH) as conn:
            recs = [x for x in A.VC.check_reproducibility(conn, uid, cid) if x.name.startswith("hed")]
        self.assertEqual(len(recs), 2); self.assertTrue(all(x.status == "passed" for x in recs), [(x.name, x.status, x.detail) for x in recs])
        # review + report + exports accept the new shape and carry the limitation notice and the user's source
        facts = A.extract_calc_facts(A.list_calculations(uid, cid, eid))
        self.assertTrue(any(f["level"] == "RED" for f in facts["in_vivo"]["flags"]))
        rep = A.build_report_data(self.user, A.get_case(uid, cid), A.list_experiments(uid, cid), A.list_calculations(uid, cid, eid), A.list_critiques(uid, cid), [], [], False)
        blocks = A.report_blocks(rep); txt = " ".join(str(b) for b in blocks)
        self.assertIn("User-supplied reference value (unverified)", txt); self.assertIn("Hypothetical label table 2", txt)
        self.assertTrue(any(b[0] == "alert" and b[2] == A.HED_NOTICE for b in blocks)); self.assertNotIn("Toxicology guardrail status", txt)
        for fn in (A.build_docx, A.build_pdf, A.build_xlsx): self.assertGreater(len(fn(rep)), 5000)
        # biologic: BSA scaling flagged as invalid
        ss[f"vv_mod_{eid}"] = "Biologic (mAb / protein)"; self.run_main(f"vv_save_{eid}")
        rb = A.list_calculations(uid, cid, eid, "in_vivo")[0]["results"]
        self.assertEqual(rb["level"], "RED"); self.assertTrue(any("NOT appropriate for biologics" in f["msg"] for f in rb["flags"]))


if __name__ == "__main__":
    unittest.main()
