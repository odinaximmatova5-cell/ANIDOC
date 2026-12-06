"""Security helpers: password hashing, input validation, upload validation, secrets.

``bcrypt`` is imported lazily so that the rest of the package (and its tests) work without it installed;
tests that need it are skipped and reported as *not tested*.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re

from .exceptions import SecurityError, ValidationError

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,32}$")
_COMMON = {"password123", "1234567890", "qwerty12345", "letmein1234"}


def get_secret(name: str) -> str:
    """Read a secret from the environment only. Never log or return it in user-visible messages."""
    return os.environ.get(name, "").strip()


def _prehash(pw: str) -> bytes:
    # SHA-256 pre-hash avoids bcrypt's 72-byte truncation/rejection of long passphrases.
    return base64.b64encode(hashlib.sha256(pw.encode("utf-8")).digest())


_TEST_BACKEND: tuple | None = None   # (hash_fn, verify_fn); ONLY ever set by tests via the function below


def set_password_backend_for_tests(hash_fn, verify_fn) -> None:
    """Test seam: lets unit tests exercise authentication LOGIC without bcrypt installed. Production never calls this;
    the default backend is bcrypt and there is no automatic fallback. ``password_backend_name()`` reports what is active."""
    global _TEST_BACKEND
    _TEST_BACKEND = (hash_fn, verify_fn)


def reset_password_backend() -> None:
    global _TEST_BACKEND
    _TEST_BACKEND = None


def password_backend_name() -> str:
    return "bcrypt" if _TEST_BACKEND is None else "test-double"


def hash_password(pw: str) -> bytes:
    if _TEST_BACKEND is not None:
        return _TEST_BACKEND[0](pw)
    import bcrypt  # ImportError is deliberate: a missing bcrypt must fail loudly, never fall back to something weaker
    return bcrypt.hashpw(_prehash(pw), bcrypt.gensalt(rounds=12))


def verify_password(pw: str, hashed: bytes) -> bool:
    if _TEST_BACKEND is not None:
        return bool(_TEST_BACKEND[1](pw, hashed))
    import bcrypt
    try:
        return bcrypt.checkpw(_prehash(pw), bytes(hashed))
    except (ValueError, TypeError):
        return False


def validate_username(username: str) -> str:
    if not USERNAME_RE.match(username or ""):
        raise ValidationError("Username must be 3-32 characters: letters, digits, '.', '_' or '-'.")
    return username


def validate_password_strength(pw: str) -> None:
    if len(pw) < 10:
        raise ValidationError("Password must be at least 10 characters.")
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        raise ValidationError("Password must contain letters and at least one digit.")
    if pw.lower() in _COMMON:
        raise ValidationError("Password is too common.")


_UPLOAD_RULES = {
    "pdb": {"ext": {"pdb", "ent"}, "text": True},
    "ligand": {"ext": {"pdb", "sdf", "mol2", "xyz"}, "text": True},
    "csv": {"ext": {"csv", "tsv", "txt"}, "text": True},
}


def validate_upload(filename: str, data: bytes, kind: str, max_bytes: int) -> str:
    """Validate an uploaded file and return its decoded text. Raises :class:`SecurityError` on any violation.

    Checks: allowed extension for ``kind``, size limit, no NUL bytes, UTF-8/latin-1 decodability, and a minimal
    content signature for PDB files (must contain ATOM/HETATM records).
    """
    rules = _UPLOAD_RULES.get(kind)
    if rules is None:
        raise SecurityError(f"Unknown upload kind: {kind}")
    ext = (filename.rsplit(".", 1)[-1] if "." in filename else "").lower()
    if ext not in rules["ext"]:
        raise SecurityError(f"File type '.{ext}' is not allowed for {kind} uploads.")
    if len(data) > max_bytes:
        raise SecurityError(f"File exceeds the {max_bytes // (1024 * 1024)} MB limit.")
    if len(data) == 0:
        raise SecurityError("File is empty.")
    if b"\x00" in data:
        raise SecurityError("Binary content detected; only text files are accepted.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    if kind == "pdb" and not re.search(r"^(ATOM  |HETATM)", text, flags=re.M):
        raise SecurityError("No ATOM/HETATM records found: this does not look like a PDB file.")
    return text
