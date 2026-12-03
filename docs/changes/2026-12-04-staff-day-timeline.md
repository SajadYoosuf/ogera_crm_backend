# Staff day timeline: IST days, lead events, 5-minute route, device-time pings

Companion note: [field map and attendance UI](../../../ogera_crm_web/docs/changes/2026-12-04-field-map-timeline-attendance.md) in `ogera_crm_web`.

## What changed

- `GET /staff/locations/day-timeline` and `GET /staff/locations/history` now take the day from the business clock (`business_time.ist_day_bounds`). Before, the day started at UTC midnight, so pings from 00:00 to 05:30 IST were filed under the previous day.
- The day timeline adds a `lead_added` event for each lead the employee created that day (not soft-deleted). Like activity events, it takes the position of the nearest GPS ping within 20 minutes.
- The `route` in the day timeline is sampled: the first point, then one point per 5 minutes, and always the last ping. Event matching and `distanceKm` still use every stored ping.
- Fixed a 500 on the day timeline: the ping query did not select `accuracy_m`, which the distance calculation reads.
- Earlier uncommitted work in the same files, now included: `POST /staff/location` accepts `accuracy_m` and `recorded_at` (device time). Stored history is idempotent per employee and time, and the live position only moves forward.
- New `tests/test_staff_locations.py` (9 tests) covers live state, the IST boundary, sampling, distance and timeline events.

## Access / data impact

- Read endpoints keep the admin and manager role gate. No new endpoint and no role change.
- Schema: `migrations/009_staff_location_accuracy_and_device_time.sql` adds a nullable `accuracy_m` column to `staff_locations` and `staff_location_history`. Run it once per tenant before deploying a backend that writes `accuracy_m`. It is not run by this commit.
- Day boundaries follow the server's clock zone (`business_time.server_offset`). The API server must run in IST for days to match staff days.

## Verification

- `tests/test_staff_locations.py`: 9 passed.
- `tests/test_attendance_month.py`: 11 passed.
- Not run: the full backend suite. The live-location and timeline behaviour has not been checked against a migrated database or against a real mobile device.

## Known issues or not done yet

- Not in this commit, on purpose:
  - `routes/password_reset.py` and `docs/changes/2026-12-03-password-reset-async-email.md`. The uncommitted change returns 404 for an unknown email, where the previous version returned the same 200 reply for every email. That lets anyone check which emails have accounts. Needs a decision before commit.
  - `migrations/staff_location_attendance_ddl.sql`. The uncommitted regeneration removes the `roles` and `branches` table definitions. Needs review.
  - `docs/mobile-api.md`. It describes the password-reset flow above.
- The 5-minute sampling interval is fixed in code, not configurable.
- Lead and contact `created_at` values come from the database default. Timestamps are treated as naive UTC, the same as contact events.
