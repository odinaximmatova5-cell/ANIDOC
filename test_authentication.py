"""Authentication LOGIC tests. Password hashing uses a clearly-labelled TEST DOUBLE (not bcrypt) so the lockout, audit and
enumeration rules can be verified without the library. bcrypt itself is covered by test_security.TestBcrypt (skipped here if absent)."""
import datetime as dt, hashlib, os, secrets, sqlite3, sys, tempfile, unittest
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
import core.database as DB  # noqa: E402
from core import authentication as AU, security as S  # noqa: E402
from core.session import SessionPolicy, evaluate, load_policy  # noqa: E402


def fake_hash(pw): salt = secrets.token_hex(8); return f"fake${salt}${hashlib.sha256((salt + pw).encode()).hexdigest()}".encode()
def fake_verify(pw, h):
    try: _, salt, dig = bytes(h).decode().split("$"); return hashlib.sha256((salt + pw).encode()).hexdigest() == dig
    except ValueError: return False


class TestAuthentication(unittest.TestCase):
    PW = "Str0ng-Passw0rd!"

    def setUp(self):
        S.set_password_backend_for_tests(fake_hash, fake_verify)
        self.t = tempfile.TemporaryDirectory(); self.p = os.path.join(self.t.name, "a.db"); DB.migrate(self.p, os.path.join(self.t.name, "bk"))
        self.assertEqual(AU.register_user(self.p, "alice", "Alice A", "a@x.org", "Lab", self.PW, self.PW), (True, "Account created. You can now sign in."))

    def tearDown(self): S.reset_password_backend(); self.t.cleanup()

    def audit(self): 
        with DB.connect(self.p) as c: return [tuple(r) for r in c.execute("SELECT action,user_id,detail FROM audit_log ORDER BY id")]

    def test_backend_is_bcrypt_by_default_and_test_double_is_reported(self):
        self.assertEqual(S.password_backend_name(), "test-double"); S.reset_password_backend(); self.assertEqual(S.password_backend_name(), "bcrypt")
        S.set_password_backend_for_tests(fake_hash, fake_verify)

    def test_registration_rules(self):
        cases = [("a", "A", "", self.PW, self.PW, "Username must be"), ("bob", "", "", self.PW, self.PW, "Full name"), ("bob", "B", "not-an-email", self.PW, self.PW, "e-mail"),
                 ("bob", "B", "", self.PW, self.PW + "x", "do not match"), ("bob", "B", "", "short1", "short1", "at least 10"), ("bob", "B", "", "nodigitsatall!!", "nodigitsatall!!", "digit"),
                 ("ALICE", "Dup", "", self.PW, self.PW, "already taken")]       # username uniqueness is case-insensitive
        for u, fn, em, pw, cf, msg in cases:
            with self.subTest(u=u, msg=msg):
                ok, m = AU.register_user(self.p, u, fn, em, "", pw, cf); self.assertFalse(ok); self.assertIn(msg, m)

    def test_password_is_never_stored_or_audited_in_plaintext(self):
        AU.authenticate(self.p, "alice", "wrong-password-123")
        with DB.connect(self.p) as c:
            blob = " ".join(str(dict(r)) for r in c.execute("SELECT * FROM users")) + " ".join(str(dict(r)) for r in c.execute("SELECT * FROM audit_log"))
        self.assertNotIn(self.PW, blob); self.assertNotIn("wrong-password-123", blob)

    def test_login_success_updates_last_login_and_is_audited(self):
        u, msg = AU.authenticate(self.p, "alice", self.PW)
        self.assertEqual((u["username"], msg), ("alice", "ok")); self.assertEqual([a[0] for a in self.audit()], ["register", "login_success"])
        with DB.connect(self.p) as c: self.assertIsNotNone(c.execute("SELECT last_login FROM users").fetchone()[0])

    def test_no_user_enumeration_same_message_for_unknown_and_wrong_password(self):
        a, b = AU.authenticate(self.p, "nobody", "x"), AU.authenticate(self.p, "alice", "wrong-password-123")
        self.assertEqual(a, (None, "Invalid username or password.")); self.assertEqual(b, a)
        acts = self.audit(); self.assertIn(("login_failed", None, "unknown username=nobody"), acts)

    def test_lockout_after_five_failures_blocks_even_correct_password_then_expires(self):
        t0 = dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.timezone.utc)
        for _ in range(5): AU.authenticate(self.p, "alice", "bad-password-1", now=t0)
        u, msg = AU.authenticate(self.p, "alice", self.PW, now=t0 + dt.timedelta(minutes=5))
        self.assertIsNone(u); self.assertIn("temporarily locked", msg)
        u, msg = AU.authenticate(self.p, "alice", self.PW, now=t0 + dt.timedelta(minutes=11))
        self.assertEqual(msg, "ok")
        acts = [a[0] for a in self.audit()]
        self.assertIn("account_locked", acts); self.assertIn("login_blocked_locked", acts)

    def test_failures_reset_after_success(self):
        for _ in range(4): AU.authenticate(self.p, "alice", "bad-password-1")
        self.assertEqual(AU.authenticate(self.p, "alice", self.PW)[1], "ok")
        for _ in range(4): AU.authenticate(self.p, "alice", "bad-password-1")
        self.assertEqual(AU.authenticate(self.p, "alice", self.PW)[1], "ok")        # 4+4 non-consecutive failures never lock

    def test_sql_metacharacters_in_username_are_inert(self):
        for bad in ("alice' OR '1'='1", "alice'; DROP TABLE users;--", "' UNION SELECT * FROM users--"):
            self.assertEqual(AU.authenticate(self.p, bad, "x"), (None, "Invalid username or password."))
        with DB.connect(self.p) as c: self.assertEqual(c.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1)

    def test_control_characters_are_stripped_from_names(self):
        AU.register_user(self.p, "carol", "Car\x00ol\x07 C", "", "In\x1fst", self.PW, self.PW)
        with DB.connect(self.p) as c: self.assertEqual(tuple(c.execute("SELECT full_name,institution FROM users WHERE username='carol'").fetchone()), ("Carol C", "Inst"))


class TestSessionPolicy(unittest.TestCase):
    def test_evaluate(self):
        p = SessionPolicy(30)
        self.assertEqual(evaluate(None, 1000.0, p), "new")
        self.assertEqual(evaluate(1000.0, 1000.0 + 30 * 60, p), "active")          # exactly at the limit is still active
        self.assertEqual(evaluate(1000.0, 1000.0 + 30 * 60 + 1, p), "expired")

    def test_policy_loading_cannot_disable_the_timeout(self):
        self.assertEqual(load_policy({}).idle_timeout_minutes, 60)
        self.assertEqual(load_policy({"ONCO_SESSION_TIMEOUT_MIN": "abc"}).idle_timeout_minutes, 60)
        self.assertEqual(load_policy({"ONCO_SESSION_TIMEOUT_MIN": "0"}).idle_timeout_minutes, 5)
        self.assertEqual(load_policy({"ONCO_SESSION_TIMEOUT_MIN": "-10"}).idle_timeout_minutes, 5)
        self.assertEqual(load_policy({"ONCO_SESSION_TIMEOUT_MIN": "120"}).idle_timeout_minutes, 120)


if __name__ == "__main__":
    unittest.main()
