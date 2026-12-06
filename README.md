# OncoResearch Research-Support Platform

Streamlit application for preclinical oncology research support: dose-response (IC50/EC50), statistics, HED arithmetic, docking-result evaluation, protein-structure viewing, structured peer-review feedback, research chat, case history, and DOCX/PDF/XLSX reports.

**Release label: Prototype + Development Release components** (see `docs/IMPLEMENTATION_STATUS.md`). Not a medical device, not a clinical dosing tool, not scientifically or clinically validated. See `docs/KNOWN_LIMITATIONS.md`.

## Layout
- `app.py` — Streamlit entry point (original features preserved; now uses the engines below; still contains legacy helpers).
- `core/` — config, logging (secret redaction), security, authentication (lockout + audit), session timeout, result contract, migrations + backup.
- `modules/` — `statistics` (15 methods), `dose_response` (identifiability-aware 4PL), `docking_evaluator` (imported scores only), `ai_reviewer` (structured, no score), `validation_center` — independently tested and used by the app.
- `database/` — versioned SQL migrations, repositories (datasets, analyses, audit log).
- `tests/` — 177 tests (`python -m unittest discover -s tests -t .`; also collectable by pytest). The in-app **Validation Center** runs them and reports passed / failed / not tested.
- `legacy/app_monolith_v1.py` — untouched v1.0.0 baseline. `docs/` — audits, methodology, validation, status.

## Run
```bash
pip install -r requirements.txt
streamlit run app.py
python -m unittest discover -s tests -t .      # or: pip install -r requirements-dev.txt && pytest
```
Environment: `ONCO_DB_PATH`, `ONCO_BACKUP_DIR`, `ANTHROPIC_API_KEY` (optional), `ONCO_LLM_MODEL`. Never commit keys. SQLite data is lost on ephemeral hosts unless a persistent volume is mounted.

## Using the engines directly
```python
from modules.dose_response.model import fit_four_pl
from modules.statistics.methods import welch_t_test
r = fit_four_pl(conc, replicate_lists, unit="µM")   # r.status may be "not_identifiable" -> no numeric IC50 is returned
print(r.to_json())
```
Read `docs/IMPLEMENTATION_STATUS.md` before relying on any component.
