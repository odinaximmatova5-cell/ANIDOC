"""Validation Center engine (no Streamlit imports).

Status vocabulary (exactly these five):
  passed          the check was executed and succeeded
  failed          the check was executed and failed (or errored)
  not_tested      the check could not be run here (missing suite, skipped test, dependency absent)
  not_applicable  the check does not apply to this item
  inconclusive    the check ran but cannot support a pass/fail conclusion (e.g. 0 tests found, timeout, missing archived input)

A check is never reported as ``passed`` unless it was executed in this run.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.results import canonical_checksum
from core.version import SOFTWARE_VERSION

STATUSES = ("passed", "failed", "not_tested", "not_applicable", "inconclusive")
SUITES = [  # (category, display name, relative start directory)
    ("A. Software", "Unit tests", "tests/unit"),
    ("A. Software", "Integration tests", "tests/integration"),
    ("A. Software", "Regression tests", "tests/regression"),
    ("A. Software", "Security tests", "tests/security"),
    ("B. Scientific", "Scientific benchmark tests", "tests/scientific"),
]
_SAFE_ENV_DROP = ("ANTHROPIC_API_KEY",)


@dataclass
class ValidationRecord:
    category: str
    name: str
    status: str
    detail: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise ValueError(f"invalid validation status {self.status!r}")


def parse_unittest_output(text: str) -> dict[str, Any]:
    """Parse ``python -m unittest -v`` output. Counts are taken from the executed run, never assumed."""
    ran = re.search(r"^Ran (\d+) tests? in ([\d.]+)s", text, flags=re.M)
    skipped = re.search(r"skipped=(\d+)", text)
    failures = re.search(r"failures=(\d+)", text)
    errors = re.search(r"errors=(\d+)", text)
    total = int(ran.group(1)) if ran else 0
    f, e, s = (int(m.group(1)) if m else 0 for m in (failures, errors, skipped))
    bad = re.findall(r"^(?:FAIL|ERROR): (.+)$", text, flags=re.M)
    skipped_names = re.findall(r"^(.+?) \.\.\. skipped (.+)$", text, flags=re.M)
    return {"total": total, "failures": f, "errors": e, "skipped": s, "passed": max(total - f - e - s, 0),
            "bad_tests": bad, "skipped_tests": skipped_names, "ran_line_found": bool(ran), "seconds": float(ran.group(2)) if ran else None}


def run_suite(root: str | Path, category: str, name: str, rel_dir: str, timeout: int = 300) -> ValidationRecord:
    root = Path(root)
    start = root / rel_dir
    if not start.is_dir() or not any(start.glob("test*.py")):
        return ValidationRecord(category, name, "not_tested", f"No test files found in '{rel_dir}' in this deployment.")
    env = {k: v for k, v in os.environ.items() if k not in _SAFE_ENV_DROP}
    tmp = tempfile.mkdtemp(prefix="onco_validation_")
    env["ONCO_DB_PATH"] = os.path.join(tmp, "validation.db")   # tests must never touch the real database
    env["ONCO_BACKUP_DIR"] = os.path.join(tmp, "bk")
    t0 = time.time()
    try:
        p = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(start), "-t", str(root), "-v"], cwd=str(root), env=env,
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return ValidationRecord(category, name, "inconclusive", f"Timed out after {timeout}s; no conclusion can be drawn.")
    except OSError as exc:
        return ValidationRecord(category, name, "not_tested", f"Could not start the test runner: {exc}")
    out = (p.stdout or "") + "\n" + (p.stderr or "")
    r = parse_unittest_output(out)
    detail = f"{r['total']} test(s): {r['passed']} passed, {r['failures']} failed, {r['errors']} errors, {r['skipped']} skipped (= not tested)."
    extra = {**r, "returncode": p.returncode, "duration_s": round(time.time() - t0, 2)}
    if r["bad_tests"]:
        detail += " Failing: " + "; ".join(r["bad_tests"][:5])
    if not r["ran_line_found"] or r["total"] == 0:
        extra["output_tail"] = out[-1500:]
        return ValidationRecord(category, name, "inconclusive", "The runner produced no test results (import error or empty suite). " + detail, extra)
    if p.returncode != 0 or r["failures"] or r["errors"]:
        return ValidationRecord(category, name, "failed", detail, extra)
    return ValidationRecord(category, name, "passed", detail, extra)


def skipped_records(rec: ValidationRecord) -> list[ValidationRecord]:
    """One ``not_tested`` record per skipped test, so a suite-level 'passed' can never hide what was not executed."""
    out = []
    for test, reason in rec.extra.get("skipped_tests", []):
        short = test.split(" (")[0]
        out.append(ValidationRecord(rec.category, f"Skipped: {short} [{rec.name}]", "not_tested", f"Test was skipped, not executed: {reason}"))
    return out


def run_test_suites(root: str | Path, timeout: int = 300) -> list[ValidationRecord]:
    out: list[ValidationRecord] = []
    for c, n, d in SUITES:
        rec = run_suite(root, c, n, d, timeout)
        out.append(rec)
        out += skipped_records(rec)
    return out


# ---------------------------------------------------------------------------
# C. data integrity   D. reproducibility  (operate on the user's archived data)
# ---------------------------------------------------------------------------
def check_dataset_integrity(conn, user_id: int, case_id: int) -> list[ValidationRecord]:
    rows = conn.execute("SELECT id,name,version,checksum,content_json FROM datasets WHERE user_id=? AND case_id=? ORDER BY id", (user_id, case_id)).fetchall()
    if not rows:
        return [ValidationRecord("C. Data quality", "Dataset integrity", "not_applicable", "No archived datasets for this case.")]
    out = []
    for r in rows:
        label = f"Dataset '{r['name']}' v{r['version']} (id {r['id']})"
        try:
            ok = canonical_checksum(json.loads(r["content_json"])) == r["checksum"]
        except (ValueError, TypeError) as exc:
            out.append(ValidationRecord("C. Data quality", label, "failed", f"Stored content is not valid JSON: {exc}"))
            continue
        out.append(ValidationRecord("C. Data quality", label, "passed" if ok else "failed",
                                    "Stored content matches its SHA-256 checksum." if ok else "Stored content does NOT match its recorded checksum: the dataset was altered after archiving."))
    return out


def check_reproducibility(conn, user_id: int, case_id: int) -> list[ValidationRecord]:
    """Re-execute archived analyses from archived inputs and compare with the stored results."""
    from database.repositories.analyses import AnalysisRepository, DatasetRepository
    from services.analysis_service import compare_with_stored, rerun_docking, rerun_dose_response, rerun_hed, rerun_reviewer, rerun_statistical
    arepo, drepo = AnalysisRepository(conn), DatasetRepository(conn)
    items = arepo.list(user_id, case_id)
    if not items:
        return [ValidationRecord("D. Reproducibility", "Archived analyses", "not_applicable", "No archived analyses for this case.")]
    out = []
    for it in items:
        label = f"{it['module']} / {it['method']} ({it['id'][:8]})"
        stored = arepo.get(user_id, it["id"])
        if it["module"] not in ("statistics", "dose_response", "ai_reviewer", "docking_evaluator", "hed"):
            out.append(ValidationRecord("D. Reproducibility", label, "not_applicable", "No re-run procedure exists for this module."))
            continue
        ds = drepo.get(user_id, stored["dataset_id"]) if stored and stored.get("dataset_id") else None
        if not ds:
            out.append(ValidationRecord("D. Reproducibility", label, "inconclusive", "The archived input dataset is missing: reproducibility cannot be claimed."))
            continue
        try:
            new = (rerun_statistical(ds["content"]) if it["module"] == "statistics" else rerun_reviewer(ds["content"]) if it["module"] == "ai_reviewer"
                   else rerun_docking(stored["parameters"], ds["content"]) if it["module"] == "docking_evaluator"
                   else rerun_hed(stored["parameters"], ds["content"]) if it["module"] == "hed"
                   else rerun_dose_response(stored["parameters"], ds["content"]))
        except Exception as exc:  # noqa: BLE001
            out.append(ValidationRecord("D. Reproducibility", label, "failed", f"Re-execution raised {type(exc).__name__}: {exc}"))
            continue
        cmp = compare_with_stored(stored["full_result"], new)
        det = "Re-run reproduced the stored scientific content (relative tolerance 1e-9)." if cmp["reproduced"] else "Re-run differs: " + "; ".join(cmp["differences"][:4])
        if cmp["environment_differences"]:
            det += f" Environment differs from original: {cmp['environment_differences']}."
        out.append(ValidationRecord("D. Reproducibility", label, "passed" if cmp["reproduced"] else "failed", det))
    return out


def new_run_id() -> str:
    return uuid.uuid4().hex


def save_records(conn, user_id: int | None, case_id: int | None, run_id: str, records: list[ValidationRecord]) -> None:
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    conn.executemany("INSERT INTO validation_records(user_id,case_id,run_id,category,name,status,detail,software_version,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                     [(user_id, case_id, run_id, r.category, r.name, r.status, r.detail[:2000], SOFTWARE_VERSION, now) for r in records])


def summarize(records: list[ValidationRecord]) -> dict[str, int]:
    return {s: sum(1 for r in records if r.status == s) for s in STATUSES}
