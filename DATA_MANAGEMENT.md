# Data Management

## What is stored (SQLite, `ONCO_DB_PATH`, default `research_platform.db`)
| Table | Content | Notes |
|---|---|---|
| `users` | username, full name, optional e-mail/institution, bcrypt hash, failed-attempt counter, lock time | no plaintext passwords |
| `cases`, `experiments`, `case_notes`, `chat_messages` | the researcher's text and plan | free text; user is responsible for content |
| `calculations`, `critiques` | UI-shaped results of in-vitro / HED / docking / reviews | legacy shape kept for compatibility |
| `datasets` | archived analysis inputs, **SHA-256**, version (identical content under the same name is not duplicated; changed content = new version). Never modified after insertion. | |
| `analyses` | full `ScientificResult` JSON: method, parameters, result, warnings, software + dependency versions, `validation_status` (default `not_validated`) | |
| `review_decisions` | researcher's accept/reject/defer + note per AI finding | |
| `validation_records` | outcome of each executed validation check | statuses: passed/failed/not_tested/not_applicable/inconclusive |
| `audit_log` | security-relevant events; kept even after the user's data is deleted | |
| `schema_migrations` | applied migration versions | |

## What is **not** stored
Passwords (only bcrypt hashes), API keys, uploaded structure files (only the parsed view for the session; the *pocket-analysis note* the user chooses to save is text), original uploaded spreadsheets.

## Persistence — read this before deploying
The database is a file on the application's filesystem. On **ephemeral hosts** (e.g. Streamlit Community Cloud) it is erased on restart/redeploy. Use a persistent volume or another host, and back up (below). The software cannot detect an ephemeral filesystem.

## Integrity, backup and recovery
- Migrations run in one transaction each; for an existing database a **backup is created and integrity-checked first** (`core/database.py`); if the backup fails, no migration runs.
- Recovery: stop the app, copy a file from `ONCO_BACKUP_DIR` over `ONCO_DB_PATH`, restart (migrations are idempotent). **Recovery has been tested only as "backup opens and passes `PRAGMA integrity_check`", not as a full disaster-recovery drill.**
- Validation Center **C** re-hashes every archived dataset and reports tampering/corruption.

## Retention and deletion
Deleting a case or experiment removes its experiments, calculations, critiques, notes and chat via `ON DELETE CASCADE`; `analyses` rows for the case are removed with the case, `audit_log` is retained. There is **no automatic retention schedule** and no secure-erase of the SQLite file (freed pages may remain until `VACUUM`).

## Multi-user scaling
SQLite suits a small number of concurrent users. PostgreSQL has **not** been evaluated or implemented; migrate only with a tested procedure and a backup.
