# Known Limitations
*Current as of stage 5 (see `IMPLEMENTATION_STATUS.md`). Release label: Prototype + Development Release components.*

**Scope.** Research-support software. Not a medical device, not a clinical dosing tool, and **not scientifically, experimentally or clinically validated.** "Tests passed" means the software behaves as documented on the listed test cases.

## Software / environment
- Real Streamlit rendering, real `bcrypt`, browsers (3Dmol.js) and network services (RCSB, LLM, literature APIs) were **not available** during development; those paths are untested. UI tests use a **fake Streamlit** (logic and DB writes, not rendering).
- `pytest`, `ruff`, `mypy`, coverage were not available; tests are `unittest`-style and were run with `python -m unittest` (1 test skipped: real bcrypt).
- Tested only with Python 3.12.3 / NumPy 2.5.4 / SciPy 1.18.1 / pandas 3.0.6. Dependency minimums in `requirements.txt` are untested.
- `app.py` is still a large file with legacy CRUD helpers beside the `core/` package; the architecture migration is incomplete.

## Components still on legacy code
- *(resolved)* HED now uses `modules/hed` (no built-in dose limits). Remaining: the Km table is a transcription that has not been independently re-verified; user-supplied reference values are never verified.
- **Power / sample-size calculator** in the Protocol tab: two-sample t-test model only (verified against Cohen's tables); the reviewer applies it only to t-tests.
- **Co-pilot**: mixes stored project facts with general advice and does not separate evidence from speculation or track sources; LLM answers are unverified.
- **Legacy reviews/results** stored by v1.0 keep their old format (including an unvalidated 0–100 score) and are labelled as legacy.

## Scientific
- Statistical tests assume independent observations (except paired tests); diagnostics are warnings, not proof of assumptions. Not implemented: Welch ANOVA, repeated-measures/mixed models, Dunn's test, survival analysis, power for tests other than the two-sample t-test.
- Dose-response: Wald confidence intervals are approximate and are reported only for identifiable fits; profile-likelihood intervals are not implemented. Warning thresholds are heuristics. Technical replicates are treated as independent.
- Docking: scores are rankings from another program, **not** measured affinities; threshold and resolution are heuristics; re-docking RMSD is user-supplied and unverified.
- **AI reviewer**: deterministic rules; it can miss paraphrases and cannot judge merit; its usefulness and error rates have **not** been validated against expert reviewers; it produces no score. LLM narratives are unvalidated (only «quoted» passages are checked against the submission).
- No citation is verified or generated anywhere in the platform; no literature module exists yet.

## Data and security
- SQLite on the application filesystem: **lost on ephemeral hosts** unless a persistent volume is used; unencrypted; backups are taken before migrations only (no schedule).
- Session timeout is enforced on the next interaction, not instantly. No MFA, password reset, registration rate limiting, or SRI for the 3Dmol CDN script. PHI protection is advisory only. See `SECURITY.md`.

## Reporting
- Reports include protocol, calculations, reviews (with decisions), limitations of the reviewer and the HED notice, but not yet a full methods/formulas/references section for every analysis; CSV export of reports is not implemented (JSON export exists per analysis).
