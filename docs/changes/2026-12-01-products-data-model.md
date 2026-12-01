# Products data model (Phase 5)

Date: 2026-12-01
Scope: backend only. Web has no work in this phase. Routes for products come in a later phase.

## What changed

- **Models.**
  - `models/product.py`: `Product` (`products`). Name, `price` and `offer_price` as Numeric(12, 2), SKU, description, `is_active`, JSONB `data`, audit columns. Index `(is_active, name)`.
  - `models/product_field_definition.py`: `ProductFieldDefinition` (`product_field_definitions`). Defines the keys allowed in `products.data`, with label, type, options, required, order, list flag and active flag.
  - `models/contact_product.py`: `ContactProduct` (`contact_products`). One row per contact and product. Unique `(contact_id, product_id)`, CHECK `quantity > 0`, indexes on `contact_id` and `product_id`.
  - `models/__init__.py` imports and exports the three new models. This makes them part of the shared metadata, so tenant provisioning creates them for new tenants.
- **Schemas.** `schemas/product.py` (ProductCreate, ProductUpdate, ProductResponse, ContactProductCreate, ContactProductResponse) and `schemas/product_field_definition.py` (create, update, response). Money uses `Decimal` with max 12 digits and 2 decimals.
- **Service.** `services/product_service.py`. Rules:
  1. `offer_price`, when set, must be ≤ `price`. Both must be ≥ 0.
  2. `quantity` must be > 0.
  3. Product `data` is checked against the active field definitions: required, dropdown options, number, boolean, text. Keys with no definition are allowed, the same as contact profile data.
  4. `unit_price_snapshot` is the offer price if set, otherwise the list price.
  
  The rule functions are pure, so they test without a database. Errors are `HTTPException(422)` with one plain sentence. `ensure_valid_product()` runs rules 1 and 3 together.
- **Migration.** `migrations/003_products_module.sql`. Creates the three tables and three indexes with `CREATE TABLE IF NOT EXISTS` and `CREATE INDEX IF NOT EXISTS`, in one transaction. It is run per tenant with `psql -v schema=<tenant_schema>`, which sets `search_path` for the script. It needs `contacts` and `employees` in that schema.
- **Tests.** `tests/test_product_service.py`, 28 tests covering the rules above.

## Access / data impact

- No change to roles, permissions or any existing table. Nothing reads the new tables yet.
- The migration is additive: it creates three tables and three indexes. No drops, no data changes.
- **Not run against any shared or live database.** Run it per tenant schema only after a backup and a review of the SQL. Run it on a local database first.

## Verification

- `tests/test_product_service.py`: 28 passed, run with the project's `.venv`.
- Model DDL was compiled for PostgreSQL and compared with the migration. Columns, types, constraint names and indexes match.
- Migration run on a throwaway PostgreSQL 18 cluster (scratch folder, its own port, deleted afterwards), against stub `contacts` and `employees` tables in a test schema:
  - first run created the three tables and three indexes; second run skipped them all with notices and committed (idempotent);
  - tables landed in the named tenant schema, not `public`;
  - CHECK on `quantity > 0`, UNIQUE on `(contact_id, product_id)`, and CHECK on `field_type` each refused bad rows; a valid row inserted.
- **Not verified:** the migration against a real tenant schema, and any API route, because routes are not in this phase. The UNIQUE on `product_field_definitions.field_name` is in the DDL but was not exercised by a test insert.
- Full backend test suite: see the final message for the result.

## Decisions taken where the plan was open

- **Base, not SQLModel.** The plan said SQLModel, but the newest models (`contact_field_definition`, `contact`) use the `Base` + `Mapped` style. `Base` shares SQLModel's registry, so the new models are created by `create_all` like the others.
- `contact_products.quantity` is `Numeric(12, 2)` with default 1. The plan gave no scale.
- `contact_products.unit_price_snapshot` is NOT NULL.
- `product_field_definitions.field_name` is UNIQUE per tenant, so `products.data` keys map to one definition.
- Unknown keys in `products.data` are allowed, to match contact profiles.

## Known issues or not done yet

- No routes or endpoints yet. The service rules are not reachable over HTTP until the next phase.
- `services/product_service.py` has no database tests for `load_field_definitions` or `ensure_valid_product`. Only the pure rules are tested.
- Not committed. Commit with this note once the phase is reviewed.
