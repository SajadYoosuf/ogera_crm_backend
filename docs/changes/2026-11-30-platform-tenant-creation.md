# Platform tenant creation API + admin page (backend MVP)

Date: 2026-11-30

## What changed

- `POST /platform/tenants` creates a company (tenant) with its first admin. Body: `name`, `category`, `owner_name`, `owner_email`, `owner_password`, `owner_phone` (optional). Returns 201 with the tenant id, schema name, category and owner email. The password is never returned.
- `GET /platform/tenants` returns a small HTML form for the platform admin (no company data on the page). Form fields only, no sidebar. Inline CSS, light and dark, phone-width friendly. Source: `platform_pages/tenant_create.html`.
- Access: the POST needs the header `X-Platform-Key`, which must equal the `PLATFORM_ADMIN_KEY` env var. Wrong or missing key: 401. `PLATFORM_ADMIN_KEY` unset: 503 (endpoint off). This is not an employee login.
- What one creation does (one transaction, rolled back on any error):
  1. Checks the company name (case-insensitive) and the owner email are free. Taken name or email: 409.
  2. Inserts `public.tenants` (status `active`) and `public.tenant_profiles` (category).
  3. PostgreSQL only: `CREATE SCHEMA <slug>` and `SET LOCAL search_path` to it. The slug is derived from the name (`Acme Corp!` → `acme_corp`; names starting with a digit get `co_`; `public`, `information_schema` and `pg_*` get `co_`).
  4. Creates every tenant table (the metadata models with no explicit schema) inside that schema.
  5. Seeds the 7 standard roles (same slugs as `scripts/new_tenant/init_tenant_schema.sql`), the default dropdown options and pipeline stages (`settings_catalog.seed_defaults`).
  6. Creates the owner as an active `admin` employee (argon2 hash, phone stored as last 10 digits) and registers the email in `public.employee_tenant_map`, so the owner can log in.
- New model `models/tenant_profile.py` (`public.tenant_profiles`). Category lives here, not on `public.tenants`, so the rows the login path reads are unchanged.
- `settings_catalog.seed_defaults(db, commit=True)`: new optional `commit` flag. Default behaviour unchanged.
- `config.py`: `PLATFORM_ADMIN_KEY`.
- Files: `services/tenant_provisioning.py`, `routes/platform_tenants.py`, `schemas/platform_tenant.py`, `models/tenant_profile.py`, `platform_pages/tenant_create.html`, `scripts/migrate_tenant_profiles.sql`, `tests/test_platform_tenants.py`. Wiring in `routes/__init__.py`, `main.py`, `models/__init__.py`, `config.py`.

## Access / data impact

- New endpoint, guarded by `PLATFORM_ADMIN_KEY`. Anyone with the key can create companies and first admins on the live database. Keep the key in the server environment only; do not commit it.
- New public table `public.tenant_profiles`. **Must be created on the live database before the POST is used**: run `scripts/migrate_tenant_profiles.sql` once. The app does not create tables at startup. Until then, POST fails with a database error and nothing else changes.
- Creating a company writes to the live database: a new schema with every tenant table, default roles and options. Nothing existing is altered, but there is no undo endpoint yet.
- `PLATFORM_ADMIN_KEY` must be added to the production environment (Vercel or `.env`) to switch the endpoint on.

## Verification

- `tests/test_platform_tenants.py`: 11 tests, all pass on SQLite. They cover the page, key checks (401/503), a full create followed by the owner logging in, duplicate name (409), duplicate email (409), weak password (422), name with only symbols (422), optional phone, and schema name rules.
- Full suite, compared against a clean export of HEAD: no test fails that passes on HEAD. The suite has about 320 failing tests on HEAD and in the working tree (SQLite-related and interference between files). These are not caused by this change; I did not fix them.
- **Not run:** the PostgreSQL path (`CREATE SCHEMA`, `SET LOCAL search_path`, `create_all` into the new schema). SQLite has no schemas, so the tests skip that code. It must be checked on a throwaway PostgreSQL database before relying on it. I did not connect to the live database.
- **Not run:** the HTML page in a browser. It was written against the same field names the route expects, but its look and the fetch flow were not checked on screen.

## Known issues or not done yet

- No rate limit on the key check. Use a long random `PLATFORM_ADMIN_KEY`.
- No list, edit or deactivate for tenants; no audit log of who created a company.
- Role permissions for the non-admin roles are a starting guess; review them in Settings → Roles.
- Branches are not seeded; add them per company in Settings.
- Schema name collisions are rejected with 409, not suffixed.
- Not committed. Change note is part of the same change set as the code.
