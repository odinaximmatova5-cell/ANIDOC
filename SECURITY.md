# Security

*Self-assessment by the developers. **Not** an independent security assessment, penetration test or certification. Controls below were verified only by the automated tests named; nothing was tested against a live deployment.*

## Implemented controls (with the tests that exercise them)
| Area | Control | Tests |
|---|---|---|
| Passwords | bcrypt (cost 12) on a SHA-256 pre-hash (no 72-byte truncation); minimum 10 characters with letters + digit; common-password list. A missing `bcrypt` raises — there is **no silent fallback**. | policy tests ✅; **real bcrypt round-trip: NOT TESTED in the development environment** (skipped) |
| Login | 5 consecutive failures → 10-minute lockout that also rejects the correct password; failures reset on success; unknown user and wrong password give the same message and a dummy hash check (reduces enumeration/timing signal) | `test_authentication` ✅ (logic run with a labelled test double for hashing) |
| Audit trail | `audit_log` records register, login success/failure, lockout, blocked login, logout, session timeout, deletes, report compile/download, review decisions, analyses saved, validation runs. Passwords are never written (tested); API keys are not passed to the audit function (by design, not separately tested). | ✅ |
| Session | Idle timeout (`ONCO_SESSION_TIMEOUT_MIN`, default 60, minimum 5 — cannot be disabled). Enforced on the **next interaction** (Streamlit cannot push a logout to an idle tab). `session_state` lives in server memory per browser session; it is not browser-secure storage. | ✅ |
| Workspace isolation | Every repository query is scoped by `user_id`; cross-user reads/writes raise `PermissionError` or return nothing | ✅ |
| SQL | All values parameterised; dynamic SQL is built only from constants; SQL-metacharacter usernames are inert | ✅ |
| Uploads | Extension allow-list per kind, 15 MB limit, empty/binary (NUL) rejection, PDB ATOM/HETATM signature, path-like names rejected; pasted text size-limited (paste limit not separately tested) | `test_security`, UI test ✅ |
| Secrets | API key from `ANTHROPIC_API_KEY` or sidebar (session memory only, never stored); log filter redacts keys/tokens/`password=`; the Validation Center removes the key from the test subprocess environment | ✅ |
| Outbound network | One fixed HTTPS host (RCSB) with timeout and size cap | not tested (no network) |
| Output | `unsafe_allow_html` only with `html.escape`d content; LLM text rendered as Markdown without raw HTML | reviewed by reading |
| Database | Versioned migrations; verified backup before any migration on an existing DB; rollback on failure | ✅ |

## Known gaps (open)
- Real bcrypt and real Streamlit/browser behaviour untested here.
- No rate limiting on registration; no password reset / e-mail verification; no MFA.
- Database file is **not encrypted**; filesystem permissions are the deployment's responsibility.
- 3Dmol.js is loaded from a CDN **without Subresource Integrity** (hash not computed offline). Host the file locally for strict environments.
- PHI protection is advisory text only. Do not enter identifiable patient data.
- No automated dependency-vulnerability scanning (`pip-audit` not available here).
- Lockout is per account (an attacker can deliberately lock a known username).

## Reporting / operations
Set `ONCO_DB_PATH` on a persistent, access-controlled volume; schedule copies of `ONCO_BACKUP_DIR`; rotate any API key that was ever pasted into a shared screen.
