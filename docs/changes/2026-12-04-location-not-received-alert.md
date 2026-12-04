# Location not received alert (backend)

Web note: `ogera_crm_web/docs/changes/2026-12-04-location-not-received-alert.md`.

## What changed

`GET /staff/locations/live` (`routes/staff_locations.py`):

- Two new fields: `onDuty` (open attendance record today) and `missingSince`
  (UTC; set when a checked-in person has nothing newer than 5 minutes, measured
  from the later of check-in and the last point's device time).
- Checked-in field staff who never sent a point are now listed, with null
  coordinates and state `connection_lost`.
- Existing fields and state values are unchanged.

## Access / data impact

Same admin/manager access. Read only. No schema change or migration.

## Verification

- `tests/test_staff_locations.py` (7 new cases) and `test_attendance_month.py`
  pass on in-memory SQLite.
- `tests/test_mobile_api.py` has 10 failures that also occur with the previous
  committed `staff_locations.py`.
- Not run against PostgreSQL. The full test suite was not run.
- `uv lock --check` fails: `uv.lock` is out of date. Commit 7146e3d's message
  wrongly lists this check as run successfully. That commit does not change
  `pyproject.toml` or `uv.lock`.
- The app import check, with isolated test settings, passed.

## Known issues / not done yet

- The server cannot tell why points stopped: no network, permission off, phone
  off, app killed, or only inaccurate GPS fixes (the app drops those over 100 m).
- A phone clock more than 5 minutes slow causes a false alert.
- Only today's attendance counts; a session left open past midnight is not flagged.
- No push notification to staff or manager.
- Existing: the endpoint loads the full location history of every listed employee
  to read the last two points. This should be limited before the table grows.
