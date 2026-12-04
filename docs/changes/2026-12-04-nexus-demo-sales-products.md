# nexus_demo: products, sales and Alembic 0002

## What changed

Brought the `nexus_demo` tenant schema up to the same state as `ventino` and `ajmi_puttopodi`:

1. Applied `migrations/003_products_module.sql` (products, product_field_definitions, contact_products).
2. Applied `migrations/004_sales_module.sql` (sales, sale_items, sale_payments, sale_sequences).
   Both were run in one transaction via psycopg2, with the schema name set to `nexus_demo`.
3. Ran `alembic -x schema=nexus_demo upgrade head`: `0001` (quotation tables) and `0002` (expenses).

No repository files changed in this step. This note records the database change.

## Access / data impact

- Additive only: new tables in `nexus_demo`. No existing table was altered and no rows were changed or deleted.
- Applied to the live shared database (`.env` host), with explicit approval in chat.

## Verification

- Read-only check after the change: `nexus_demo` has `products`, `sales`, `expenses`, and `alembic_version` = `0002`.
  `ventino` and `ajmi_puttopodi` also show `0002`.
- Not run: application tests against `nexus_demo`; no API calls were made to the tenant.

## Known issues / not done yet

- Migration `004_sales_module.sql` still hardcodes `SET LOCAL search_path TO ventino;` and is marked "local database only". It was applied here with the schema name swapped, and the file itself was not changed.
- Migration `004b_contacts_phone_unique.sql` was not applied to any tenant (it needs a duplicate-phone check first).
- Backend test suite still shows 322 failures (see the migrate_all commit message); not verified as pre-existing.
