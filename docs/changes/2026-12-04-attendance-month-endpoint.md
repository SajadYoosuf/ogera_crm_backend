# Attendance month endpoint

## What changed

**`routes/attendance.py`**
- Added `GET /attendance/month?year=&month=` endpoint
- Any employee can call it for their own data; admin/manager can pass `userId` to view another employee
- Returns one `DayAttendance` entry per calendar day: `date`, `status`, `checkin_at`, `checkout_at`, `duration_minutes`, `distance_km`
- Status values: `present` (checked in + out), `active` (session open), `absent` (no record on a weekday), `off` (Sunday with no record), `future` (day > today)
- Returns a `MonthSummary`: `present_days`, `absent_days`, `total_hours`, `total_km`, `avg_checkin_time` (HH:MM)
- Added imports: `calendar`, `defaultdict`, `server_offset` from `business_time`, `StaffLocationHistory`, `_route_distance_m` from `routes.staff_locations`

**`tests/test_attendance_month.py`** (new file)
- 11 tests covering: present day, absent day, active/open session, Sunday off, future days, summary accumulators, avg check-in time, admin cross-user access, non-admin 403, invalid month param

## Implementation notes

- Two DB queries for the whole month: one for `StaffAttendance`, one for `StaffLocationHistory` (not one per day — B5 requirement)
- Location pings are grouped by business-clock day in Python (UTC → local via `server_offset()`)
- `checkin_at` is stored in local business time (via `ist_now()`), so it is used directly for the avg calculation without an offset conversion

## Access / data impact

- No schema change — reads existing `staff_attendance` and `staff_location_history` tables
- Any authenticated employee can call the endpoint; `userId` parameter requires admin/manager role

## Verification

```
pytest tests/test_attendance_month.py -v
11 passed in 5.80s
```

Full suite not run (pre-existing failures unrelated to this change exist in `test_contact_creation_rules.py`).

## Known issues / not done

- `active` days are not counted in `present_days` summary (by design — session not yet closed)
- `total_km` on the summary includes all days with location pings, not just present/active days
