# Implementation Status
*Updated 2026-12-05 (stage 6) · branch `scientific-grade-development` · release label: Prototype + Development Release components. No component is scientifically validated.*

## Completed (implemented AND tested here)
- Phase 1 audits; Phase 2 plan; git baseline + dev branch.
- `core/` (result contract, redacting logger, config, security helpers, migrations with backup/rollback) and `database/` repositories — wired into `app.py` (`init_db()` now runs versioned migrations; analyses/datasets/audit_log/validation_records are written).
- `modules/statistics` (38 tests) and `modules/dose_response` (20 tests incl. CI-coverage simulation) — **now used by the app**: in-vitro tab uses `fit_four_pl` through `modules/dose_response/adapter.py`; non-identifiable fits show no number; provenance, quality checks, limitations, references and JSON download are shown; each analysis is archived with dataset checksum.
- **Statistics tab** (15 tests, `services/analysis_service.py`): pasted data parsed without silently dropping tokens, missing-value policy explicit, no pre-filled demo data.
- **Reproducibility (partial):** archived analyses can be re-run from archived inputs and compared (UI + Validation Center).
- **Validation Center (partial):** categories A–D executed for real; statuses passed/failed/not_tested/not_applicable/inconclusive; records persisted. 
- Audit fixes S-01, S-08, S-09; S-04/S-05 fixed in the live in-vitro workflow (legacy engine retained in `app.py` only for a cross-check test and for reading old results).
- **AI Peer Reviewer rebuilt (Phase 6, part 1)** — `modules/ai_reviewer` v2.0.0: 12 review dimensions; every finding has ID, severity (Critical/Major/Moderate/Minor/Informational), type (confirmed issue / missing information / observation), verbatim or computed evidence, explanation, recommendation, confidence + uncertainty; **no score**; missing information never Critical; presence of a term is only an observation. Researcher decisions (accept/reject/defer + note) persisted (`review_decisions`, migration 004), shown in Word/PDF/Excel reports; reviews archived and re-run in the Validation Center. LLM mode: output labelled unvalidated, score parsing removed, «quoted» passages verified against the submission. Legacy reviewer kept only for old results and regression tests.
- `modules/statistics/power.py`: two-sample-t power only (matches Cohen tables); the reviewer no longer applies it to other tests.
- **Security hardening (Phase 9, most):** login/registration moved to `core/authentication.py` (+ `core/security.py` backend seam, `core/session.py`); lockout, enumeration-resistant messages, **audit trail** (login/failure/lockout/logout/timeout/delete/report/decision/analysis/validation), **idle session timeout**, upload validation in the viewer; `SECURITY.md`, `DATA_MANAGEMENT.md` written; audit SEC-02/04/05 mitigated, SEC-07 partially.
- **Docking evaluator (Phase 5, part 1)** — `modules/docking_evaluator`: imported scores only, CSV import, every dropped row reported with reason, user-set direction/threshold/resolution, rank groups, Ki-equivalent only on request, re-docking RMSD recorded as passed/failed/not tested, archived and re-run in the Validation Center. Tables start **empty**; synthetic examples are opt-in and auto-labelled (also for IC50).
- **HED module** (`modules/hed`, wired into the app): conversion arithmetic only; **built-in dose ceilings and legacy `compute_hed` removed**; reference values require a user-supplied source; dose not pre-filled; archived and re-run; reports/Excel relabelled (no "guardrail status", no "MRSD"); co-pilot dose wording and prompts neutralised.
- 190 tests; 189 executed and passed, 1 skipped (real bcrypt).

## Partially completed
- Phase 3/9: `app.py` still has its own legacy CRUD/DB helpers beside `core/database`; no registration rate limiting, no MFA/password reset; SRI for the 3Dmol CDN script and database encryption open.
- Phase 4: the Protocol-tab **power calculator is still the legacy function** (verified vs Cohen tables for two-sample t only; `modules/statistics/power.py` is the tested copy).
- Phase 7: no version-comparison view; re-run only for statistics and dose-response.
- Phase 8: no scheduled/automatic runs; no benchmark datasets from external sources.
- Phase 6 part 2: co-pilot still mixes project facts with generic advice and gives no evidence/speculation separation or source tracking; its offline engine now uses the structured reviewer.
- Phase 12 docs: written — audits, architecture plan, roadmap, limitations, statistical methods, methodology, validation, changelog, README, status. Missing: INSTALLATION, USER_GUIDE, API_REFERENCE, DEPLOYMENT, final ARCHITECTURE.

## Not implemented
Phases 5 (structure metadata/chain selection only), 10, 11, 14 (and the remaining Phase 9 gaps above): co-pilot evidence/speculation separation; literature module; session timeout; 16-section navigation; new report sections (methods/limitations/references, CSV/JSON export of reports).

## Not tested
Real Streamlit rendering (only a fake harness), real bcrypt (1 test skipped), 3Dmol.js in a browser, RCSB/LLM/network paths, pytest/ruff/mypy/coverage, SciPy < 1.18.

## Requires external configuration
`ANTHROPIC_API_KEY` (optional LLM), network access for RCSB and 3Dmol.js CDN, persistent volume for SQLite on ephemeral hosts.

## Requires independent scientific validation
Everything. In particular: HED Km table and drug reference ceilings (unverified, uncited), docking class thresholds, reviewer heuristics, dose-response warning thresholds.

## Exact next task
1. **Co-pilot (Phase 6 remainder, audit S-12):** every answer split into *Evidence from your stored data* (quoted with source IDs) / *General explanation* (labelled, no sources implied) / *Open questions*; no clinical or dosing recommendations; LLM answers verified for «quoted» evidence as in the reviewer; refuse to present unverifiable claims as facts.
2. Reports: methods/formulas/limitations/references section per analysis (from each `ScientificResult`) + CSV export.
3. Structure visualisation: chain selection, residue identification, structure metadata (source + retrieval date), export.
4. Replace the legacy power calculator in the Protocol tab with `modules/statistics/power.py`; delete the legacy duplicates in `app.py` (`fit_dose_response`, `evaluate_docking`, `rule_based_review`, legacy power) once their regression tests are re-pointed at the modules.
5. Remaining docs: INSTALLATION, USER_GUIDE, API_REFERENCE, DEPLOYMENT, final ARCHITECTURE. Literature module (needs network; cannot be tested here).

## Commands to continue
```bash
cd ONCORESEARCH && git checkout scientific-grade-development
python -m unittest discover -s tests -t .      # expect: Ran 190 tests ... OK (skipped=1) when bcrypt is absent
```
Unresolved: real bcrypt path unverified; pytest/ruff/mypy never run; UI never run under real Streamlit.
