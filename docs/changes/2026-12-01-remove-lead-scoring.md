# Remove lead scoring (MVP scope)

Cross-app note: the web side is in `ogera_crm_web/docs/changes/2026-12-01-remove-lead-scoring.md`.

## What changed

- `services/lead_service.py`: removed `compute_score()` and every call to it (create, update). `create_lead` and `update_lead` no longer touch `score`. Docstrings and the step list updated.
- `models/lead.py`: removed the `score` mapped attribute. The `leads.score` column is no longer read or written by the ORM.
- `schemas/lead.py`: removed `score` from `LeadResponse` and `LeadListItem`. **API response no longer includes `score`.**
- `lead_export.py`: removed the "Score" column from CSV/XLSX export.
- `lead_import.py`: removed the score calculation during Excel/CSV import; import of `compute_score` removed.
- `docs/modules/leads.md`: section 4 (scoring rules) replaced with a removal note; sample responses and flow diagram updated.

## Access / data impact

- No migration was run. The live `leads.score` column is still in the database and is **not dropped**.
- Existing scores stay in the table but are no longer shown or returned.
- The one-off script `scripts/import_excel_as_leads.py` has its own score logic and writes `score` via raw SQL. It is left untouched. If the column is dropped later, that script must be updated first.
- **Before deploying**, check the live column definition. If `leads.score` is `NOT NULL` with no default, inserts will fail once the ORM stops writing it. Fix options (need your OK, not run here): `ALTER TABLE <tenant>.leads ALTER COLUMN score SET DEFAULT 0;` or `ALTER TABLE <tenant>.leads DROP COLUMN score;`.

## Verification

- Ran `py_compile` and `ast.parse` on every changed Python file: OK.
- `pyflakes` on changed files: the unused `SmallInteger` import was fixed. Remaining warnings (`Employee`/`Branch` undefined annotations, unused imports in `lead_import.py`) were already there and are untouched.
- `pytest`: **not run**. The local environment is missing `sqlmodel` (no venv activated), so `tests/conftest.py` fails to import.
- No backend tests reference `score`.

## Known issues or not done yet

- DB column `leads.score` still exists (see above).
- `scripts/import_excel_as_leads.py` still computes and writes scores (one-off script, out of scope).
- Not committed.
