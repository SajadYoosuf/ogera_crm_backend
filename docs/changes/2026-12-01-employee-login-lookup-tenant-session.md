# Employee routes: tenant session and login lookup

## What changed

- `routes/employees.py`
  - `directory`, `list`, `get`, `create` and `delete` now use `get_tenant_db` instead of `get_db`. `get_db` has no `search_path`, so these queries read `public`, not the tenant schema. `update` already used `get_tenant_db`.
  - `create`: the email must be free in this tenant and in `public.employee_tenant_map` (409 otherwise). It also inserts the login row `public.employee_tenant_map(email, tenant_id)`. Before this, a new employee could not log in.
  - `update` (email change): the login row moves in the same transaction as the employee row. The separate public session and its second commit are removed, so a failure can no longer leave the two out of step.
  - `delete` (soft delete): removes the login row for the employee's email and tenant. The tenant row still reserves the email inside the tenant (`_email_taken`).
  - New helpers: `_email_in_login_lookup`, `_tenant_id_for`, `_commit`. `_commit` commits the session and its connection, because the session joins the connection's transaction.
- `tests/test_employee_tenant_session.py` (new, SQLite): login row on create, login after create, cross-tenant email refused, soft delete removes the login row, email still reserved in-tenant after delete, a failed email change rolls back, email change moves the login row, and no employee route uses `get_db`.
- `tests/test_employee_tenant_isolation_pg.py` (new, PostgreSQL): two tenant schemas, list and detail isolation, create lands in its own tenant, cross-tenant email refused. Skipped unless `TEST_POSTGRES_URL` is set.

## Access / data impact

- Live data: existing employees created through `POST /employees` before this change have no login row and cannot log in. Check and backfill with the queries in the section below. Nothing was run against the live database.
- Employee list, detail and directory now run in the caller's tenant schema. Before, they read `public`.
- Soft-deleted employees no longer hold a global login row. Their email can now be created in another tenant. It stays reserved in their own tenant.

## Verification

- SQLite: `tests/test_employee_tenant_session.py` 7 passed. Employee suites: 77 passed, 8 failed. The 8 failures existed before this change and come from test-side mismatches: the bare-path tests (`/employees` vs `/api/v1/employees`, run here with a scratch prefix plugin), `role` vs `role_slug`, `is_active` int vs bool, and mail stubs returning `None`.
- PostgreSQL isolation test: written, not run. No local database URL was available.
- Not run: the full suite, `tests/test_isolation.py` (it failed with "error launching git" on this machine, not investigated), and any check against the live database.

## Known issues or not done yet

- `_commit` relies on the tenant session's connection commit; confirm on PostgreSQL that the create and email-change rows are durable.
- Backfill for existing employees (run by hand against the live DB after review; replace `ventino` if the schema differs):

```sql
-- Find active employees with no login row
SELECT e.email FROM ventino.employees e
LEFT JOIN public.employee_tenant_map m ON lower(m.email) = lower(e.email)
WHERE m.email IS NULL AND e.deleted_at IS NULL;

-- Add the missing login rows
INSERT INTO public.employee_tenant_map (email, tenant_id)
SELECT lower(e.email), t.id
FROM ventino.employees e
JOIN public.tenants t ON t.schema_name = 'ventino'
WHERE e.deleted_at IS NULL
  AND NOT EXISTS (SELECT 1 FROM public.employee_tenant_map m WHERE m.email = lower(e.email));
```

- The 8 test-side mismatches above are not fixed.
- Not committed. Commit with this note after review.
