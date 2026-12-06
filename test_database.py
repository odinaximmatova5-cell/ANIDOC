import json, os, sqlite3, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
import core.database as DB  # noqa: E402
from core.exceptions import MigrationError  # noqa: E402
from core.results import ScientificResult  # noqa: E402
from database.repositories.analyses import AnalysisRepository, AuditRepository, DatasetRepository  # noqa: E402
from database.repositories.reviews import ReviewDecisionRepository  # noqa: E402


def fresh(tmp):
    p = os.path.join(tmp, "t.db"); DB.migrate(p, os.path.join(tmp, "bk")); return p


def seed(conn):
    for u in ("alice", "bob"):
        conn.execute("INSERT INTO users(username,full_name,password_hash,created_at) VALUES(?,?,?,?)", (u, u, b"x", "now"))
    conn.execute("INSERT INTO cases(user_id,name,case_type,status,created_at,updated_at) VALUES(1,'A-case','Research project','Active','n','n')")


class TestMigrations(unittest.TestCase):
    def test_fresh_then_idempotent(self):
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "a.db")
            self.assertEqual(DB.migrate(p, os.path.join(t, "bk")), [1, 2, 3, 4])
            self.assertEqual(DB.migrate(p, os.path.join(t, "bk")), [])
            c = sqlite3.connect(p)
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"users", "cases", "experiments", "datasets", "analyses", "audit_log", "schema_migrations", "validation_records", "review_decisions"} <= tables)

    def test_legacy_database_is_adopted_backed_up_and_data_preserved(self):
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "legacy.db")
            c = sqlite3.connect(p); c.executescript(DB.discover_migrations()[0][2]); seed(c); c.commit(); c.close()  # legacy DB: no schema_migrations
            applied = DB.migrate(p, os.path.join(t, "bk"))
            self.assertEqual(applied, [1, 2, 3, 4])
            backups = list(Path(t, "bk").glob("*.db"))
            self.assertEqual(len(backups), 1)
            for f in (p, str(backups[0])):
                n = sqlite3.connect(f).execute("SELECT COUNT(*) FROM cases").fetchone()[0]
                self.assertEqual(n, 1)

    def test_failed_migration_rolls_back_atomically(self):
        with tempfile.TemporaryDirectory() as t:
            p = fresh(t)
            mig = Path(t, "mig"); mig.mkdir()
            (mig / "005_bad.sql").write_text("CREATE TABLE should_not_exist(a INTEGER);\nINSERT INTO nonexistent_table VALUES(1);\n")
            orig = DB.MIGRATIONS_DIR
            DB.MIGRATIONS_DIR = mig
            try:
                with self.assertRaises(MigrationError):
                    DB.migrate(p, os.path.join(t, "bk"))
            finally:
                DB.MIGRATIONS_DIR = orig
            c = sqlite3.connect(p)
            self.assertIsNone(c.execute("SELECT 1 FROM sqlite_master WHERE name='should_not_exist'").fetchone())

    def test_backup_missing_file_raises_and_backup_is_valid(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(MigrationError):
                DB.backup_database(os.path.join(t, "none.db"), os.path.join(t, "bk"))
            p = fresh(t)
            b = DB.backup_database(p, os.path.join(t, "bk"))
            self.assertEqual(sqlite3.connect(str(b)).execute("PRAGMA integrity_check").fetchone()[0], "ok")


class TestRepositories(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.p = fresh(self.t.name)
        with DB.connect(self.p) as c: seed(c)

    def tearDown(self): self.t.cleanup()

    def test_dataset_dedup_and_versioning_and_isolation(self):
        with DB.connect(self.p) as c:
            r = DatasetRepository(c)
            id1, new1 = r.add(1, 1, "viab", {"conc": [1, 2], "y": [3, 4]})
            id2, new2 = r.add(1, 1, "viab", {"y": [3, 4], "conc": [1, 2]})   # same content, different key order
            id3, new3 = r.add(1, 1, "viab", {"conc": [1, 2], "y": [3, 5]})   # changed content -> version 2
            self.assertEqual((id1, new1, id2, new2, new3), (id1, True, id1, False, True))
            self.assertEqual(r.get(1, id3)["version"], 2)
            self.assertIsNone(r.get(2, id1))                                 # bob cannot read alice's dataset
            with self.assertRaises(PermissionError): r.add(2, 1, "x", {})    # bob cannot write into alice's case

    def test_analysis_roundtrip_and_isolation_and_nan_safety(self):
        res = ScientificResult("statistics", "Welch", "1.0", {"alpha": 0.05}, {"n": 3}, "abc", {"p": float("nan"), "t": 2.0})
        with DB.connect(self.p) as c:
            a = AnalysisRepository(c)
            aid = a.save(1, 1, res)
            got = a.get(1, aid)
            self.assertEqual(got["method"], "Welch"); self.assertIsNone(got["full_result"]["result"]["p"])
            self.assertEqual(got["validation_status"], "not_validated")      # never claims validation by default
            self.assertIsNone(a.get(2, aid))
            self.assertEqual(a.list(2, 1), [])
            with self.assertRaises(PermissionError): a.save(2, 1, res)

    def test_audit_log_retained_after_user_data_deleted(self):
        with DB.connect(self.p) as c:
            AuditRepository(c).log(1, "delete_case", "case", "1", "test")
            c.execute("DELETE FROM users WHERE id=1")
            self.assertEqual(c.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM cases").fetchone()[0], 0)  # cascade removed workspace data


class TestDeletionCascade(unittest.TestCase):
    def test_deleting_a_case_removes_all_dependent_rows_but_keeps_audit_log(self):
        with tempfile.TemporaryDirectory() as t:
            p = fresh(t)
            with DB.connect(p) as c:
                seed(c)
                c.execute("INSERT INTO experiments(user_id,case_id,title,created_at,updated_at) VALUES(1,1,'e','n','n')")
                c.execute("INSERT INTO critiques(user_id,case_id,experiment_id,engine,created_at) VALUES(1,1,1,'x','n')")
                c.execute("INSERT INTO calculations(user_id,case_id,experiment_id,kind,created_at) VALUES(1,1,1,'in_vitro','n')")
                c.execute("INSERT INTO case_notes(user_id,case_id,note_type,title,created_at) VALUES(1,1,'General','n','n')")
                c.execute("INSERT INTO chat_messages(user_id,case_id,role,content,created_at) VALUES(1,1,'user','hi','n')")
                ds, _ = DatasetRepository(c).add(1, 1, "d", {"a": 1})
                AnalysisRepository(c).save(1, 1, ScientificResult("m", "x", "1", {}, {}, "c", {}), ds)
                ReviewDecisionRepository(c).set(1, 1, "F-001", "accept")
                AuditRepository(c).log(1, "x")
                c.execute("DELETE FROM cases WHERE id=1")
                for table in ("experiments", "critiques", "calculations", "case_notes", "chat_messages", "datasets", "analyses", "review_decisions"):
                    self.assertEqual(c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], 1)


class TestReviewDecisions(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.p = fresh(self.t.name)
        with DB.connect(self.p) as c:
            seed(c)
            c.execute("INSERT INTO experiments(user_id,case_id,title,created_at,updated_at) VALUES(1,1,'e','n','n')")
            c.execute("INSERT INTO critiques(user_id,case_id,experiment_id,engine,created_at) VALUES(1,1,1,'x','n')")

    def tearDown(self): self.t.cleanup()

    def test_upsert_map_isolation_validation_and_cascade(self):
        with DB.connect(self.p) as c:
            r = ReviewDecisionRepository(c)
            r.set(1, 1, "F-001", "accept", "agree"); r.set(1, 1, "F-001", "reject", "changed my mind"); r.set(1, 1, "F-002", "defer")
            self.assertEqual(r.get_map(1, 1), {"F-001": ("reject", "changed my mind"), "F-002": ("defer", "")})   # upsert, not duplicate
            self.assertEqual(c.execute("SELECT COUNT(*) FROM review_decisions").fetchone()[0], 2)
            self.assertEqual(r.get_map(2, 1), {})                                                                  # other user sees nothing
            with self.assertRaises(PermissionError): r.set(2, 1, "F-001", "accept")                                # other user cannot write
            with self.assertRaises(ValueError): r.set(1, 1, "F-001", "approved")
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute("INSERT INTO review_decisions(user_id,critique_id,finding_id,decision,updated_at) VALUES(1,1,'F-9','bogus','n')")
            c.execute("DELETE FROM critiques WHERE id=1")
            self.assertEqual(c.execute("SELECT COUNT(*) FROM review_decisions").fetchone()[0], 0)               # cascade


if __name__ == "__main__":
    unittest.main()
