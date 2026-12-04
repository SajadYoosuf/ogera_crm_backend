# Expense table — Alembic revision 0002

## What changed

- `alembic/versions/0002_create_expenses.py` (new): revision `0002`, revises `0001`.
  Creates the `expenses` table and its three indexes in the target tenant schema,
  using `CREATE ... IF NOT EXISTS`, so it is safe on tenants where
  `migrations/010_expenses.sql` already ran. `downgrade()` drops the table.
- `models/expense.py`: added the two CHECK constraints (`amount >= 0`,
  `status IN ('pending','approved','rejected')`) so the ORM model matches the migration
  and Alembic autogenerate shows no diff.

## Access / data impact

- Schema change only: one new table, `expenses`, per tenant schema.
- No existing rows are read, changed or deleted.
- Not run against any database in this session. The live shared database is untouched.

## Verification

- `py_compile` and `ast.parse` on both files: OK.
- Not run: `alembic upgrade`, offline SQL render, or autogenerate comparison. Alembic is
  declared in `pyproject.toml` but is not installed in `.venv`, and the local `alembic/`
  folder shadows the package when run with `-m`.

## Known issues / not done yet

- Run per tenant: `alembic -x schema=<tenant> upgrade head`, or
  `python alembic_tools/migrate_all.py upgrade head` for all tenants.
- Before running on live data, confirm which tenants already have `expenses` from
  `010_expenses.sql`. The `IF NOT EXISTS` guard makes this harmless, but the
  `alembic_version` table of those tenants will still be at `0001` or empty.
- Bill photo upload (`bill_photo_url`) has no upload endpoint yet.
