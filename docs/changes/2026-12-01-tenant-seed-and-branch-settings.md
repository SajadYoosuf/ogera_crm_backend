# Tenant starting data, branch and employee branch rules

Date: 2026-12-01
Web side of this change: `ogera_crm_web/docs/changes/2026-12-01-settings-company-lists.md`

## What changed

- `services/tenant_provisioning.py`
  - Roles a new company gets: `admin` and `manager` (protected, `is_system=1`), plus `sales_executive` and `tele_caller`. `team_lead`, `field_executive` and `support` were removed; no code uses them. Permissions match the Ventino rows.
  - Lead sources a new company gets: 8 rows from Ventino (Walk-in, Referral, Meta Ads, Website, WhatsApp, JustDial, GMB, Field Visit).
  - Lead statuses a new company gets: 9 rows from Ventino (New … Not Qualified). The Ventino row `vilichitt_eduthilla` is not included.
  - Branches are not seeded. Each company adds its own in Settings.
  - Districts are still seeded from `settings_catalog.DEFAULT_ENUMS` (14 Kerala districts).
  - New constants: `PROTECTED_ROLE_SLUGS`, `STANDARD_LEAD_SOURCES`, `STANDARD_LEAD_STATUSES`.
- `routes/branches.py`
  - Every route now uses `get_tenant_db`. Before, the list and get routes used `get_db`, which does not switch schema.
  - New: `GET /branches/all` (admin and manager, includes inactive), `POST /branches`, `PATCH /branches/{id}` (rename, turn on or off), `DELETE /branches/{id}` (409 while any employee or contact uses it).
  - Branch code is made from the name with `settings_catalog.slugify`. It does not change on rename.
- `schemas/branch.py`: `BranchCreate`, `BranchUpdate`.
- `schemas/employee.py`: removed the hardcoded branch list (`malappuram`, `perinthalmanna`, `kottakkal`) and its validator. The route already checks the branch code against the company's active branches, so a new company's branches are accepted.
- Tests:
  - `tests/test_tenant_initial_data.py`: runs the three seed functions on an empty SQLite database.
  - `tests/test_branches_crud.py`: branch create, rename, turn off, duplicate name, delete rules.

## Access / data impact

- Branch add, rename, turn-off and delete: admin and manager only (same guard as lead sources).
- Existing companies, including Ventino, are not changed. No migration, no data rewrite.
- New companies created after this change start with the rows listed above.
- Branch reads are now tenant-scoped. Before this change they could read the default schema.

## Verification

- `tests/test_tenant_initial_data.py` and `tests/test_branches_crud.py`: 6 passed on SQLite (`.venv`).
- **Not run:** the PostgreSQL path (`CREATE SCHEMA`, `SET LOCAL search_path`, seeding into the new schema). Needs a throwaway PostgreSQL database.
- **Pre-existing failures, not caused by this change:** the older suites (`tests/test_employees.py`, `tests/test_employee_security_fixes.py`, `tests/test_platform_tenants.py`, and others) call routes without the `/api/v1` prefix, so they get 404. This started with the API v1 mount in `main.py`. I did not fix those tests.

## Known issues or not done yet

- Role rules from the request were not implemented in the backend. `routes/roles.py` is unchanged: it still lets admin and manager delete any non-system role with no employees, whether or not it is active. The web UI only offers delete for inactive roles, so the UI is stricter than the API.
- Ventino's `sales_executive` and `tele_caller` rows have `is_system=1`. Under the current `routes/roles.py`, these cannot be deactivated.
- Renaming a branch changes its name everywhere, but employee and contact records store the branch id, so they follow the rename. Turning a branch off hides it from new dropdowns but keeps existing links.
- An employee whose branch is turned off keeps that branch until it is changed. The branch will not appear in the dropdown.
