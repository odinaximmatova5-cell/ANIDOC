"""Idle-timeout policy (pure functions; no Streamlit).

Streamlit only executes code on user interaction, so an idle browser tab is signed out on its *next* interaction,
not at the instant the timeout elapses. This is a documented limitation, not a guarantee of immediate logout.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_TIMEOUT_MIN = 60
MIN_TIMEOUT_MIN = 5


@dataclass(frozen=True)
class SessionPolicy:
    idle_timeout_minutes: int = DEFAULT_TIMEOUT_MIN


def load_policy(env: dict[str, str] | None = None) -> SessionPolicy:
    """ONCO_SESSION_TIMEOUT_MIN: invalid values fall back to 60; values below 5 are raised to 5 (the timeout cannot be disabled)."""
    raw = (os.environ if env is None else env).get("ONCO_SESSION_TIMEOUT_MIN", "")
    try:
        v = int(raw)
    except (TypeError, ValueError):
        return SessionPolicy()
    return SessionPolicy(max(v, MIN_TIMEOUT_MIN))


def evaluate(last_active_epoch: float | None, now_epoch: float, policy: SessionPolicy) -> str:
    """'new' (no activity recorded yet), 'expired', or 'active'."""
    if last_active_epoch is None:
        return "new"
    return "expired" if (now_epoch - last_active_epoch) > policy.idle_timeout_minutes * 60 else "active"
