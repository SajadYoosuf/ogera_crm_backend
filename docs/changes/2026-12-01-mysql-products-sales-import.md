# MySQL products and sales import (migration 005)

Date: 2026-12-01
Scope: backend only, one tenant schema at a time. Cross-app: none yet.

## What changed

- `migrations/005_import_mysql_products_sales.py` (new). A one-off import script. It reads `products` and `sales` from the old MySQL CRM (`DB_*` in `.env`) and writes them into a tenant schema in PostgreSQL.
  - **Products** go into `products`. `mrp` becomes `price`, `sale_price` becomes `offer_price` when it is lower than `mrp`, and `short_description` becomes `description`. Other MySQL columns (capacity, dimensions, tagline, model number, and so on) go into the JSONB `data` bag. Matching `product_field_definitions` rows are created if missing. The MySQL id is kept as `data.legacy_mysql_id`.
  - **Sales** go into `sales`, `sale_items` and `sale_sequences`. The customer is matched to an existing contact by phone key. Each sale gets one item, matched to a product by name. The sale number follows the app format `YYYY-Bnnn-nnnnn`. `idempotency_key` is `mysql-sale-<id>`.
  - Re-running skips anything already imported.
- Default run is a **dry run** that rolls back. `--apply` commits.

## Access / data impact

- Writes to the chosen tenant schema only, through `products`, `product_field_definitions`, `sales`, `sale_items` and `sale_sequences`.
- Does not create contacts. Sales whose customer phone is not in `contacts` are skipped and listed.
- Imported sales have no payments, so they show as unpaid.
- MySQL sales carry no amounts. Each sale's amount is the matched product's list price, or 0 if no product matches.
- Imported sales take `created_by` from the employee with the same email, or from `--default-employee-id`.
- Nothing in the app's routes, models or existing tables changes.

## Verification

- Compiled with `python -m py_compile`. `--help` prints the usage.
- Live dry run first (rolled back): 17 products, 17 field definitions, 3 sales matched.
- Backup of live `ventino` taken before the write: `C:\Users\user\ogera_backups\ventino_before_mysql_import_20261201_0929.dump` (pg_dump, custom format).
- Live `--apply` run with `--branch-id 1` (Malappuram) and `--default-employee-id 1`. Committed.
- After apply, live `ventino` has 17 products, 17 field definitions, 3 sales (`2026-B001-00001` to `00003`), 3 sale items and 0 payments.
- Second `--apply` run: 0 products inserted, 17 skipped; 0 sales inserted, 3 skipped. Confirms re-run safety.
- No local PostgreSQL test was run. Its `.env` credentials were rejected, and the user chose to run against live only.

## Known issues or not done yet

- Sale amounts are a guess (list price, quantity 1) and need a human check.
- Two products (MySQL id 31 and 32) have `sale_price` at or above `mrp`, so no offer price was set.
- Sales were all assigned to Malappuram and to Ventino Admin, which are placeholders.
- `material_id` is stored as a number. Its MySQL lookup table is not imported.
- Branch for imported sales must be chosen with `--branch-id`. MySQL has none.
- Live run requires a database backup and explicit approval.
