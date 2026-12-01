# Pipeline: sale prompt on Won (BE-23 to BE-25, DB-14, DB-15)

Change note: docs/changes/2026-12-01-pipeline-sale-prompt.md (backend). Web side: `ogera_crm_web/docs/changes/2026-12-01-pipeline-sale-prompt.md`.

## What changed

- **BE-23** `POST /contacts/{id}/stage` now returns `contact_id` and `sale_prompt` (true when the new stage slug is `won`). It creates nothing. Response model is `ContactStageMoveResponse` (subclass of `ContactStageResponse`). `GET /contacts/{id}/stage` is unchanged.
- **BE-24** new `GET /contacts/{id}/sale-prefill` (in `routes/contact_products.py`). Returns the contact's product lines with product name, active flag, quantity, notes, list price, offer price and the effective unit price (offer if set, else list). Also returns the contact's `name`, `phone` and `has_won`. Reading follows contact visibility (`get_live_contact`), same as the product list.
- **BE-25** `POST /sales` with `source: "pipeline"` now requires `contact_id` and a `won` row in `lead_stage_log` for that contact. Otherwise 422. Direct sales are unaffected. Check is in `services/sale_create_service.py`.
- **DB-14 (computed, nothing stored)**: new `services/sale_pending_service.py`.
  - `has_won_log(db, contact_id)`.
  - `won_pending_map(db, contact_ids)`: a contact is pending when its latest `won` row (max `changed_at`) has no `sales` row with `created_at` after it. Done in SQL with `group_by` and `EXISTS`, so no Python datetime comparison between naive and aware values.
  - `GET /contacts` items gain `sale_pending: bool` (top-level, next to `products_total`). `lead_stage` shape is unchanged.
- **DB-15** `models/lead_stage.py` declares `idx_lead_stage_log_contact_changed (contact_id, changed_at DESC)` on the model. Migration `004_sales_module.sql` already creates the same index. **No new migration file, and nothing was run against any database.**

## Access / data impact

- No schema change beyond the index already in migration 004. No new tables or columns in the database.
- A pipeline sale needs a contact that has reached Won. Staff can still only sell in their own branch (unchanged).
- The contacts list runs one extra grouped query per page (`won_pending_map`).

## Verification

- `tests/test_sale_pipeline_prompt.py` (new, 4 tests): Won move sets `sale_prompt` and creates no sale; pipeline sale without a Won row is refused; `sale_pending` true after Won and false after a sale; sale-prefill returns offer prices and notes. All pass.
- Re-ran `test_sales_create_api`, `test_sales_foundation`, `test_sales_list_api`, `test_sales_detail_api`, `test_contact_list_stage`: 74 passed together with the new file.
- `test_contacts_module.py` and `test_partner_stages.py` fail with 36 failures. The same 36 fail on a clean `HEAD` copy (checked with `git archive` into a scratch folder), so they were already failing before this change (`Lead source id is required`, 404 on stage move). Not caused by this change, not fixed here.
- Not run: the full backend suite; a live browser check. The backend `.env` points at the live database, so no server was started against it.

## Known issues or not done yet

- Not committed. The backend has other uncommitted files that are not part of this change (`docs/changes/2026-12-01-mysql-products-sales-import.md`, `migrations/005_import_mysql_products_sales.py`). They were left alone.
- `sale_pending` is not checked against a sale created by a different path than `POST /sales` (there is only one sale-creating path today).
