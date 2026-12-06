"""Researcher decisions on AI review findings (accept / reject / defer). Scoped by user_id."""
from __future__ import annotations

import datetime as dt
import sqlite3

DECISIONS = ("pending", "accept", "reject", "defer")


class ReviewDecisionRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def set(self, user_id: int, critique_id: int, finding_id: str, decision: str, note: str = "") -> None:
        if decision not in DECISIONS:
            raise ValueError(f"decision must be one of {DECISIONS}")
        if self.conn.execute("SELECT 1 FROM critiques WHERE id=? AND user_id=?", (critique_id, user_id)).fetchone() is None:
            raise PermissionError("Review not found in your workspace.")
        now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        self.conn.execute(
            "INSERT INTO review_decisions(user_id,critique_id,finding_id,decision,note,updated_at) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(critique_id,finding_id) DO UPDATE SET decision=excluded.decision, note=excluded.note, updated_at=excluded.updated_at",
            (user_id, critique_id, finding_id, decision, note[:1000], now))

    def get_map(self, user_id: int, critique_id: int) -> dict[str, tuple[str, str]]:
        rows = self.conn.execute("SELECT finding_id,decision,note FROM review_decisions WHERE user_id=? AND critique_id=?", (user_id, critique_id)).fetchall()
        return {r[0]: (r[1], r[2] or "") for r in rows}
