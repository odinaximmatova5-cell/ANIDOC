# Development Roadmap

Status legend: ✅ done & tested · 🟡 partial · ⬜ not started. Updated in `IMPLEMENTATION_STATUS.md`.

| Phase | Scope | Status |
|---|---|---|
| 1 Audit | Repo inspection, 3 audits, evidence probes | ✅ |
| 2 Architecture | Plan, branch, migration strategy | ✅ (plan) |
| 3 Foundation | config, version, exceptions, logging, security helpers, result contract, migrations runner + backup, analysis/audit repositories | 🟡 built + tested; wired into app.py (auth, migrations, archive, audit, sessions); legacy CRUD helpers remain |
| 4 Scientific correctness | Statistics module (separate methods), dose-response engine, HED, tests | ✅ engines tested and used by the app; legacy power calculator + legacy duplicates still in app.py |
| 5 Molecular | Docking *evaluation* rewrite (no Ki headline, dropped-row reporting), structure metadata/chain selection | 🟡 docking evaluator ✅ tested; structure metadata/chain selection ⬜ |
| 6 AI systems | Evidence-quoting structured reviewer; co-pilot with evidence/speculation separation | 🟡 reviewer ✅ (tested; usefulness not validated); co-pilot ⬜ |
| 7 Reproducibility | Persist manifests, re-run from archive, version comparison | 🟡 archive + re-run + compare ✅ (statistics, dose-response); version comparison ⬜ |
| 8 Validation Center | Executes real tests, reports passed/failed/not-tested | 🟡 A–D implemented and tested; no scheduling/external benchmarks |
| 9 Data & security | Session timeout, upload sniffing, audit-log wiring, retention docs | 🟡 implemented + tested (see `SECURITY.md` gaps) |
| 10 UX | 16-section navigation | ⬜ |
| 11 Reporting | Methods/limitations/reference sections, CSV/JSON | ⬜ |
| 12 Documentation | Remaining required docs | 🟡 |
| 13 Final testing | Full suite under real pytest/ruff/mypy | ⬜ (tools unavailable in this environment) |
| 14 Release | Labelled release | ⬜ |

Current release label: **Prototype** (legacy UI) + **Development Release** components (`modules/statistics`, `modules/dose_response`, `core/*`).
