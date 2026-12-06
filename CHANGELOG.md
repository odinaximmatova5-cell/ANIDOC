# Changelog
## 1.1.0-dev (branch `scientific-grade-development`)
### Added
- Audits (technical, scientific, security), architecture plan, roadmap, known limitations.
- `core/`: result contract with checksums + environment versions, config, redacting logger, security helpers, migration runner with pre-migration backup, rollback on failure.
- `database/`: migrations 001 (legacy adoption) and 002 (datasets, analyses, audit_log); repositories with per-user isolation, dataset dedup/versioning.
- `modules/statistics`: 15 separately implemented methods; `modules/dose_response`: identifiability-aware 4PL.
- 84 tests (83 run, 1 skipped); `requirements*.txt`.
### Fixed in `app.py`
- S-01 test-name substring matching → explicit test families. S-08 "WITHIN LIMITS" → "NO FLAG RAISED", HED limitation notice in UI and reports. S-09 silently dropped docking rows now reported.
### Stage 2
- App now uses `modules/dose_response` (non-identifiable fits report no number), archives analyses + datasets (checksummed, deduplicated, versioned), applies versioned migrations at start-up (backup first).
- New **Statistics** tab and **Validation Center** tab; migration 003 (`validation_records`).
- Reproducibility re-run/compare (statistics + dose-response). Fixed: correlation CI crash at |r| = 1. 115 tests.

### Stage 3
- **Structured AI reviewer v2** replaces the keyword reviewer in the live workflow (no score, quoted evidence, missing-vs-confirmed, decisions persisted, reports updated, LLM output labelled unvalidated with quote verification). Migration 004. `modules/statistics/power.py`. 146 tests.

### Stage 4
- Auth/lockout/audit moved to `core/` (tested); session idle timeout; audit entries for sensitive actions; viewer uploads validated; `SECURITY.md`, `DATA_MANAGEMENT.md`; security audit statuses updated. 161 tests.

### Stage 5
- Docking evaluator module (imported scores only) wired into the app with CSV import; empty-by-default tables with labelled synthetic examples for docking and IC50; docking archived and re-runnable. 177 tests.

### Stage 6
- HED moved to `modules/hed`; built-in per-drug dose ceilings and the legacy `compute_hed` removed; references need a user-supplied source; dose not pre-filled; HED archived/re-run; report and Excel wording neutralised; co-pilot dose wording neutralised. 190 tests.

### Unchanged
- `legacy/app_monolith_v1.py` is the preserved baseline (v1.0.0).
