-- Migration 4 (additive): the researcher's decision on each AI review finding. AI suggestions are never auto-applied.
CREATE TABLE IF NOT EXISTS review_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    critique_id INTEGER NOT NULL REFERENCES critiques(id) ON DELETE CASCADE,
    finding_id TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('pending','accept','reject','defer')),
    note TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE (critique_id, finding_id)
);
CREATE INDEX IF NOT EXISTS ix_decisions_crit ON review_decisions(user_id, critique_id);
