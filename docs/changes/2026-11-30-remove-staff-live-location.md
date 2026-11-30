# Remove staff live location module (backend)

Date: 2026-11-30

## What changed

- Deleted `routes/staff_locations.py`. It held these endpoints, all under `/staff`:
  - `POST /staff/location` (live GPS ping, upsert)
  - `GET /staff/location/me` (own last position)
  - `GET /staff/location/history` (own route for a day)
  - `GET /staff/locations/live` (admin/manager live map)
  - `GET /staff/locations/history` (admin/manager route for one employee)
- Deleted `models/staff_location.py` (`StaffLocation`) and `models/staff_location_history.py` (`StaffLocationHistory`).
- Removed the router import and `include_router` call from `main.py`, the export from `routes/__init__.py`, and the model imports/exports from `models/__init__.py`.

## Access / data impact

- The five `/staff/location*` endpoints no longer exist. Any caller, including the mobile foreground GPS service, will get 404.
- The `/staff/locations/*` manager endpoints are removed. No other role access changed.
- No migration or table drop was run. The `staff_locations` and `staff_location_history` tables still exist in every tenant schema with their existing rows. They are now unused. Dropping them needs a separate, approved change against the live database.

## Verification

- `python -m py_compile` passes on `main.py`, `routes/__init__.py`, `models/__init__.py`.
- `import main` under `.venv` loads the app with 34 routes and none under `/staff`.
- Grep finds no remaining `staff_location` / `StaffLocation` references outside `.venv`.
- Not run: the test suite (no tests exist for this module), and no request was made against a running server.

## Known issues or not done yet

- The web live-location field map is not on this branch. It lives on `feat/live-location-field-map` (`src/app/dashboard/map/page.tsx`, `src/components/StaffLiveMap.tsx`, `src/components/MapWorkspace*.tsx`, `src/lib/api/staff-locations.ts`). Its removal is pending a decision.
- The mobile app still calls `POST /staff/location`. It needs the same removal.
- The two tables are left in the database (see above).
