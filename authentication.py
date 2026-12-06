"""Registration and login against the users table, with lockout and audit trail. No Streamlit imports.

Security properties (each covered by tests/security/test_authentication.py):
* passwords are hashed with bcrypt (via core.security); plaintext is never stored, logged or written to the audit log;
* unknown user and wrong password return the same message and take comparable time (dummy hash check);
* 5 consecutive failures lock the account for 10 minutes; a locked account rejects even the correct password;
* every register / login success / login failure / lockout is recorded in ``audit_log`` in the same transaction.
"""
from __future__ import annotations

import datetime as dt
import re
import sqlite3

from .database import connect
from .exceptions import ValidationError
from .logging import get_logger
from .security import hash_password, validate_password_strength, validate_username, verify_password

MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 10
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FMT = "%Y-%m-%d %H:%M:%S"
log = get_logger("auth")
_DUMMY: bytes | None = None


def _clean(s: str | None) -> str:
    return _CTRL.sub("", s or "").strip()


def _dummy() -> bytes:
    global _DUMMY
    if _DUMMY is None:
        _DUMMY = hash_password("dummy-password-for-timing-equalisation")
    return _DUMMY


def _audit(conn: sqlite3.Connection, user_id: int | None, action: str, detail: str = "", when: dt.datetime | None = None) -> None:
    stamp = (when or dt.datetime.now(dt.timezone.utc)).strftime(_FMT)
    conn.execute("INSERT INTO audit_log(user_id,action,entity,entity_id,detail,created_at) VALUES(?,?,?,?,?,?)",
                 (user_id, action, "user", str(user_id or ""), detail[:200], stamp))


def register_user(db_path: str, username: str, full_name: str, email: str, institution: str, password: str, confirm: str) -> tuple[bool, str]:
    username, full_name, email = _clean(username), _clean(full_name), _clean(email)
    try:
        validate_username(username)
        if not full_name:
            raise ValidationError("Full name is required.")
        if email and not EMAIL_RE.match(email):
            raise ValidationError("Please enter a valid e-mail address (or leave it blank).")
        if password != confirm:
            raise ValidationError("Passwords do not match.")
        validate_password_strength(password)
    except ValidationError as exc:
        return False, str(exc)
    now = dt.datetime.now(dt.timezone.utc).strftime(_FMT)
    try:
        with connect(db_path) as c:
            cur = c.execute("INSERT INTO users(username,full_name,email,institution,password_hash,created_at) VALUES(?,?,?,?,?,?)",
                            (username, full_name[:120], email[:200], _clean(institution)[:200], hash_password(password), now))
            _audit(c, int(cur.lastrowid), "register", f"username={username[:64]}")
    except sqlite3.IntegrityError:
        return False, "That username is already taken."
    return True, "Account created. You can now sign in."


def authenticate(db_path: str, username: str, password: str, now: dt.datetime | None = None) -> tuple[dict | None, str]:
    username = _clean(username)
    now = now or dt.datetime.now(dt.timezone.utc)
    generic = "Invalid username or password."
    with connect(db_path) as c:
        row = c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if row is None:
            verify_password(password or "", _dummy())          # equalise timing
            _audit(c, None, "login_failed", f"unknown username={username[:64]}", now)
            return None, generic
        row = dict(row)
        if row.get("locked_until"):
            try:
                until = dt.datetime.strptime(row["locked_until"], _FMT).replace(tzinfo=dt.timezone.utc)
            except ValueError:
                until = None
            if until and until > now:
                mins = max(1, int((until - now).total_seconds() // 60) + 1)
                _audit(c, row["id"], "login_blocked_locked", "", now)
                return None, f"Account temporarily locked after repeated failures. Try again in ~{mins} min."
        if verify_password(password or "", row["password_hash"]):
            c.execute("UPDATE users SET failed_attempts=0, locked_until=NULL, last_login=? WHERE id=?", (now.strftime(_FMT), row["id"]))
            _audit(c, row["id"], "login_success", "", now)
            return {"id": row["id"], "username": row["username"], "full_name": row["full_name"], "email": row.get("email") or "",
                    "institution": row.get("institution") or ""}, "ok"
        fails = int(row.get("failed_attempts") or 0) + 1
        locked = None
        if fails >= MAX_FAILED_LOGINS:
            locked = (now + dt.timedelta(minutes=LOCKOUT_MINUTES)).strftime(_FMT)
            fails = 0
            _audit(c, row["id"], "account_locked", f"for {LOCKOUT_MINUTES} min after {MAX_FAILED_LOGINS} failures", now)
            log.warning("account locked: user_id=%s", row["id"])
        c.execute("UPDATE users SET failed_attempts=?, locked_until=? WHERE id=?", (fails, locked, row["id"]))
        _audit(c, row["id"], "login_failed", "wrong password", now)
        return None, generic
