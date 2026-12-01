# Products API and product definitions (Phase 6)

Backend only. The web app has no change in this phase.

## What changed

- `routes/products.py` (new)
  - `GET /products`: search by name or SKU (`q`), `active` filter, `skip`/`limit` paging. Each row carries `list_fields`: the active product fields marked `show_in_list`, with this product's value.
  - `GET /products/{id}`
  - `POST /products`: admin and manager only.
  - `PATCH /products/{id}`: admin and manager only. Deactivate with `is_active=false`. There is no delete.
- `routes/product_field_definitions.py` (new), mirroring `routes/contact_fields.py`
  - `GET /product-field-definitions`: active definitions, any employee.
  - `GET /product-field-definitions/all`: admin and manager.
  - `POST /product-field-definitions` and `PATCH /product-field-definitions/by-id/{id}`: admin and manager.
- `routes/contact_fields.py`: `POST` and `PATCH` on contact field definitions relaxed from admin to admin and manager. Reads unchanged.
- `routes/contact_products.py` (new)
  - `GET /contacts/{id}/products`: any employee.
  - `POST /contacts/{id}/products`: attaches. If the product is already attached, updates its quantity and notes and returns 200 (new line returns 201). `unit_price_snapshot` is the effective price (offer if set, else list) at first attach.
  - `PATCH /contacts/{id}/products/{product_id}`: quantity or notes.
  - `DELETE /contacts/{id}/products/{product_id}`: detach (204), writes a `record_logs` row with action `product_detached` on the contact.
- `schemas/product.py`: added list, line-update and line-response schemas.
- `routes/__init__.py` and `main.py`: register the three routers.
- `tests/test_products_api.py` (new): 24 tests.

## Access / data impact

- Staff (`sales_executive`) can read products and definitions but cannot write them.
- Contact product writes use `ensure_can_log_on_contact` (the same rule as logging on a contact). Reads need only sign-in, because every employee can open every contact.
- No schema change. The tables come from `migrations/003_products_module.sql`, which already exists. Nothing was run against a live database.

## Verification

- `tests/test_products_api.py`: 24 passed when run on its own and when run after `tests/test_contacts_module.py`.
- Full suite (`pytest tests`, SQLite): 293 failed, 351 passed. The failures are the same set as before this change, so none are new. Most come from pre-existing test pollution: `tests/test_contacts_module.py` sets `app.dependency_overrides` and never clears them. Other failures are in WhatsApp and team-access tests.
- Not run: any PostgreSQL run, and the web app.

## Known issues or not done yet

- `POST /products` does not check for duplicate SKUs. There is no unique constraint on `products.sku`.
- Attaching or changing a contact product writes no `record_logs` row. Only detach does, as the plan asked.
- `routes/contact_fields.py` still uses the legacy `get_db` dependency rather than `get_tenant_db`. This phase did not change that.
- Full-suite pollution from `tests/test_contacts_module.py` should be fixed in that file (clear overrides in its teardown).
