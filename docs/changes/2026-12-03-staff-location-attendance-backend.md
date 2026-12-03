# Staff live location and attendance (backend B1–B5)

Date: 2026-12-03
Task list: `docs/staff-location-attendance-tasks.md` (root of the workspace)

## What changed

- **Restored** the live-location module removed on 2026-11-30 (`routes/staff_locations.py`, `models/staff_location.py`, `models/staff_location_history.py`) and the attendance module removed in `23bb65d` (`routes/attendance.py`, `models/attendance.py`). Wiring added to `routes/__init__.py` and `models/__init__.py`.
- **B1 (multi-tenant):** all 8 endpoints in `routes/attendance.py` and `routes/staff_locations.py` use `get_tenant_db`, so reads and writes go to the caller's tenant schema.
- **B2 (field-only gate):** `POST /attendance/checkin` returns 403 "Check-in is only available for field staff." unless the caller's role is `sales_executive`.
- **B3 (three-state movement):** `GET /staff/locations/live` returns `connection_lost` (last ping older than 3 min), `idle` (fresh ping, under 50 m from the previous ping), or `moving` (50 m or more). Only `sales_executive` staff are listed. A staff member with only one stored ping is `idle` until a second ping arrives.
- **B4 (manager attendance list):** new `GET /attendance/list?date=YYYY-MM-DD`, admin and manager only. Returns each active sales executive with `absent`, `active` or `checked_out` (with `duration_minutes`). Date defaults to today (IST).
- **B5 (day timeline):** new `GET /staff/locations/day-timeline?userId=&date=`, admin and manager only. Returns the day's route plus `contact_added` events (contacts created by the user) and activity events (`kind='log'` interactions by the user). Each event takes the nearest GPS ping within 20 minutes, or `null` coordinates.
- **Migration:** `migrations/staff_location_attendance_ddl.sql` creates `roles`, `branches` and `employees` (the tables the staff tables depend on), then `staff_attendance`, `staff_locations` and `staff_location_history`, with indexes, in one tenant schema (replace `<TENANT_SCHEMA>` first). It is written but not run.

## Access / data impact

- Staff location endpoints (`/staff/location*`) are open to any signed-in user for their own data, as before. The manager endpoints are admin and manager only.
- `POST /attendance/checkin` is now blocked for all roles except `sales_executive`. Admin and manager can no longer check in.
- No tenant tables were found in the live database when checked. Until the tenant schema is created, all `/attendance/*` and `/staff/location*` endpoints will fail there. Tables are created by `migrations/staff_location_attendance_ddl.sql` (generated, not run). The earlier note that `staff_locations` tables still exist was wrong.
- Nothing was run against the live database.

## Verification

- `py_compile` passes on the changed route and model files.
- `import main` loads the app. The OpenAPI schema lists all 10 `attendance` and `staff` paths above.
- Not run yet: the full pytest suite (see the status in the task summary), and no endpoint was exercised with a real request or a database.

## Known issues or not done yet

- B1 migration `008_tenant_staff_attendance.sql` is not run anywhere.
- The `staff_locations` live-map query loads every history row for the listed employees, then keeps the last two per employee in Python. Fine for the current size; switch to a window query if the history grows.
- The mobile app (M0–M4) and the web (W1–W4) are out of scope for this change.
- Dropping the old `staff_locations` tables is still a separate approved change.
