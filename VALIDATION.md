# Validation Report

*Everything below was executed on 2026-12-05 in the development environment (Python 3.12.3, NumPy 2.5.4, SciPy 1.18.1, pandas 3.0.6), with `python -m unittest` (pytest/ruff/mypy not installed). "Passed" means the test ran and passed. This is software and numerical verification against stated references — **not** experimental or clinical validation.*

## A. Software validation
| Suite | Tests | Result |
|---|---|---|
| Unit (`tests/unit`: result contract, checksums, redaction, config, dose-response adapter, parser, statistics service, reproducibility re-run) | 16 | 16 passed |
| Integration (`tests/integration`: migrations/backup/rollback, repositories & isolation, deletion cascade, review-decision persistence, **UI flows on a fake Streamlit** incl. session timeout/logout/audit/upload validation, blank-table and synthetic-example safeguards, docking CSV import/archive/re-run, HED flow (user dose, cited references, biologic flag, archive/re-run), Validation Center runner and archived-data checks) | 36 | 36 passed |
| Regression (`tests/regression`: audit S-01, S-08, S-09 in `app.py`; Cohen power tables) | 8 | 8 passed; 6 of 8 fail on the untouched legacy baseline |
| Security (`tests/security`: uploads, password policy, secrets, **authentication logic: lockout, enumeration, audit, SQL-metacharacters, session policy**, bcrypt) | 17 | 16 passed, **1 skipped — real bcrypt not installed: NOT TESTED** (authentication logic is tested with a labelled hashing test double) |

## B. Scientific validation
| Suite | Tests | Result | Reference method |
|---|---|---|---|
| `tests/scientific/test_statistics.py` | 38 | 38 passed | Hand calculations; independent plain-Python formulas; numerical integration of t/F densities; closed-form F(2, d) and χ²(2) tails; brute-force/enumerated exact MWU and Wilcoxon p; published constants (t₀.₉₇₅ df 7/13/6, q₀.₉₅(3,13)=3.73) |
| `tests/scientific/test_dose_response.py` | 20 | 20 passed | Closed-form 4PL and absolute-IC50 inversion; noiseless parameter recovery (inhibition, stimulation, constrained, fixed Hill); SSE = pure error + lack of fit; determinism; **120-dataset simulation: CI coverage within 0.88–1.00 and |bias| < 0.02 log10 units**; legacy failure cases (flat, upper-plateau-only, saturated, non-monotone, extrapolated) return `not_identifiable` with no number |
| `tests/scientific/test_reviewer.py` | 29 | 29 passed | Structural invariants rather than numeric references: verbatim-quote integrity (offsets re-checked), *missing information never Critical*, no score anywhere, input never mutated, determinism, explicit test families (no substring matching), power only for two-sample t (numbers equal `modules/statistics/power`, which matches Cohen's tables), cross-field checks with unit conversion, cautious HED wording, LLM «quote» verification |
| `tests/scientific/test_docking_evaluator.py` | 14 | 14 passed | Hand-computed LE (9.3/33) and Ki-equivalent (exp(−9/RT) ≈ 253 nM), anchor-based rank groups (no transitive merging), user-controlled score direction, every dropped row reported with its reason, no Ki unless requested, no affinity/activity claims, CSV delimiter/alias/BOM parsing, determinism |
| `tests/scientific/test_hed.py` | 12 | 12 passed | Hand-computed Km ratios (3/37, 6/37, 12/37, 20/37) and HED examples; **no built-in dose limits** (an extreme dose without a user reference raises no limit flag); reference requires a source and a kind; biologic fails applicability; above-NOAEL/MTD warnings; default-weight disclosure; validation; determinism |

Bugs found *by these tests* and fixed: Spearman/Pearson confidence interval crashed (`atanh(1)`) on perfectly correlated data — now reported as undefined with a warning; Dunnett mean-difference mislabelled (SciPy returns a t-value) — corrected; one tautological assertion removed and one range check tightened (strengthened, not weakened).

Test-infrastructure defect found and fixed: the regression loader left a *stub* `bcrypt` in `sys.modules`, so the security test ran against a fake in full-suite runs (and failed because the stub is unsalted). The loader now restores `sys.modules`, and the bcrypt test refuses to run unless the genuine library is present. Lesson recorded: a stub must never be able to produce a "passed" for a real-library test.

Datasets are **synthetic** (generated from known parameters) and exist only to verify mathematics.

## C. Data quality · D. Reproducibility (implemented in the Validation Center, executed on user data)
- **C. Dataset integrity:** every archived dataset is re-hashed and compared with its recorded SHA-256 (tamper/corruption → `failed`).
- **D. Reproducibility:** archived *statistics* and *dose-response* analyses are re-executed from archived inputs/parameters and compared with the stored result (relative tolerance 1e-9). Missing archived input → `inconclusive` (reproducibility is never claimed); other modules → `not_applicable`; environment differences (e.g. other SciPy) are reported.
- Tests: tampered dataset detected; tampered stored result detected; deleted dataset → inconclusive; non-supported module → not applicable.
- **Validation Center** (tab in the app, `modules/validation_center`): runs suites A/B in a subprocess against a temporary database (API keys are removed from the child environment), parses real counts, emits one `not_tested` record per skipped test. Real run on this project (190 tests): 5 suites `passed`, **1 `not_tested` (bcrypt)**, 0 failed.
- Still not implemented: version comparison between analyses; docking/AI modules have no re-run procedure (`not_applicable`).

## Reviewer (modules/ai_reviewer) — what is and is not validated
Validated here: the *invariants above* and deterministic behaviour. **Not validated:** whether the findings are scientifically useful or complete. No comparison with expert reviewers has been made, no false-positive/false-negative rates exist, and pattern lists (controls, synonyms for readouts, over-reach words) are incomplete by construction. Hence the reviewer outputs **no score** and every finding states its uncertainty. A manual inspection of its output on a synthetic protocol found and fixed two defects (over-reach wording in the design text was missed; computed evidence did not name its source).

## E. Not tested / outside this report
Real Streamlit rendering, real bcrypt, browser 3Dmol.js, network services (RCSB, LLM), Python/SciPy versions other than those above, `pytest`, `ruff`, `mypy`, coverage measurement.
