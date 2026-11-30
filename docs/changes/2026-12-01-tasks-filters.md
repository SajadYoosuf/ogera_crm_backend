# Tasks page filters on GET /lead-tasks

Web counterpart: `ogera_crm_web/docs/changes/2026-12-01-tasks-filters-and-guidelines.md`

## What changed

- `routes/lead_tasks.py`: `GET /lead-tasks` takes five new optional query params, and each one narrows the list and the bucket counts together:
  - `due_date=YYYY-MM-DD`: tasks due on that IST calendar day.
  - `activity_type`: task type, e.g. `phone_call`.
  - `priority`: `high | medium | low | none`.
  - `status`: `todo | inprogress | completed`.
  - `contact_type=consumer | partner | lead`: the lead's linked contact type. `lead` means the lead has no linked contact yet (not converted).
- The query now outer-joins `contacts` (via `leads.contact_id`) so contact type can be filtered. This is one row per task, so counts stay exact.
- `tests/test_lead_tasks_filters.py`: new, 4 tests (priority and type, IST due day, status, contact type "lead").

## Access / data impact

Read-only. Scope rules are unchanged: staff still see only their own tasks, and heads can still filter by `assigned_to`. No schema or migration change.

## Verification

- `./.venv/Scripts/python.exe -m pytest tests/test_lead_tasks_filters.py`: 4 of 4 pass (SQLite test app).
- `tests/test_lead_tasks.py`: 14 fail with and without this change. The failures come from code outside this route: an `ImportError` for `send_due_now` and `send_scheduled_daily_reminder` in `services/followup_reminders.py`, and `actual_activity_type` / `is_overdue` missing from responses. Checked by swapping in the original route file. Not fixed here.
- Not run against PostgreSQL.

## Known issues or not done yet

- `contact_type` only matches leads that were converted. A converted lead is linked to its contact through `contact_id`.
- No new pagination or sort options.
