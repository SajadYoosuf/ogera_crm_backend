# Fix: use get_tenant_db in contact_fields, attendance, staff_locations, recent_activity

**Date:** 2026-12-03

## What changed

Four route files were injecting `get_db` (no schema set) instead of `get_tenant_db`
(sets `SET search_path TO <schema>`). On Vercel (NullPool), every request gets a
fresh connection whose default search_path is `"$user", public`, so queries for
tenant tables such as `contact_field_definitions` failed with
`relation "contact_field_definitions" does not exist`.

Locally the bug was hidden: the connection pool reused connections that had
`search_path = ventino` from earlier tenant requests, so the table was found.

Files changed (import + all `Depends(get_db)` calls):

- `routes/contact_fields.py` — 5 endpoints (list all, list active, list by type, create, update)
- `routes/attendance.py` — 3 endpoints (today, checkin, checkout)
- `routes/staff_locations.py` — 5 endpoints (get my location, update location, live staff, my history, staff history)
- `routes/recent_activity.py` — 1 endpoint (recent activity)

`leads.py` also imports `get_db` but never injects it — all handlers call
`get_session_for_schema(schema)` directly — so it was not affected.

## Access / data impact

No schema change. No data change. Only the database session dependency is updated.
Queries now run in the correct tenant schema on every request.

## Verification

- Production error traceback confirmed: `routes/contact_fields.py line 69`,
  `FROM contact_field_definitions`, `relation does not exist`.
- Diagnostic query on the production DB confirmed the table lives in
  `ventino.contact_field_definitions` and the fresh-session search_path is
  `"$user", public`.
- Local server works because pooled connections inherit `search_path = ventino`
  from earlier requests (NullPool is not used locally).
- Not tested end-to-end after this change — requires a Vercel deployment to verify.

## Known issues / not done yet

- `get_session_for_schema` sets `SET search_path` at session level and does not
  reset it when the connection returns to the local pool (not an issue on Vercel
  where NullPool is used). A follow-up should use `SET LOCAL` or reset on close.
- `services/notification_service.py dispatch_notification_push` still uses
  `SessionLocal()` without a tenant schema — same class of bug, separate fix.
