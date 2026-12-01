# Sale detail, payments, status and items (BE-16 to BE-20)

Change note: this file. Web side: [../../../ogera_crm_web/docs/changes/2026-12-01-sale-detail.md](../../../ogera_crm_web/docs/changes/2026-12-01-sale-detail.md)
Builds on: [2026-12-01-sales-module.md](2026-12-01-sales-module.md), [2026-12-01-sales-register-list.md](2026-12-01-sales-register-list.md), [2026-12-01-sales-create.md](2026-12-01-sales-create.md).

## What changed

- `routes/sales.py`: four routes added (all need sign-in; scope from `services/sales_access.py`):
  - `GET /api/v1/sales/{sale_id}`: the sale, items, payments, totals, balance, payment status, customer, branch, creator, the record_logs history, and an `actions` block (`can_record_payment`, `can_cancel`, `can_edit_items`, `next_statuses`).
  - `POST /api/v1/sales/{sale_id}/payments` (201): record a payment. Returns the full sale.
  - `PATCH /api/v1/sales/{sale_id}/status`: move the order status, or cancel. Returns the full sale.
  - `PATCH /api/v1/sales/{sale_id}/items`: replace all lines (placed or confirmed only). Returns the full sale.
- `services/sale_detail_service.py` (new): the reads and the write rules.
  - Status is forward-only, one step: `placed` → `confirmed` → `delivered`. Nothing is skipped.
  - Cancel: `placed` or `confirmed` only, manager and admin only, needs a non-blank `cancel_reason`, refused when any payment exists.
  - Delivered and cancelled sales cannot change status.
  - Payment: amount above zero and at most the balance due; `other` needs a note; refused on a cancelled sale or when nothing is owed.
  - Items: refused unless placed or confirmed; the new total may not drop below the amount already paid. Line rules are the same as create (`_validate_items` in `services/sale_create_service.py`, imported, not copied).
  - Every change writes one `record_logs` row: entity `sale` (actions `status_changed` with old and new status, `items_changed` with old and new total) or entity `sale_payment` (action `created`, new value = amount).
  - The sale row is locked `FOR UPDATE` before a payment or status change reads the paid total, so two payments cannot both fit inside the same balance.
- `schemas/sale.py`: detail, payment, action and status/items request shapes appended. Money is a 2-place decimal string.
- `tests/test_sales_detail_api.py` (new): 9 tests through the real app (SQLite): detail shape and history, out-of-scope 404, admin across branches, payment limit and logging, `other` note, forward-only status, cancel rules (role, reason, payments), item replacement and totals, items locked after delivery.

## Access / data impact

- No new table, no new column, no new migration. The writes are to `sale_payments`, `sales` (status, cancel reason, totals, notes, updated_at), `sale_items` (replaced on an items change) and `record_logs` (new rows only).
- Staff can read and change only sales in their own branch that they created. Out of scope returns 404 on every route.
- Only manager and admin can cancel. Staff can record payments and move status on their own sales.

## DB checks (DB-11, DB-12)

- **DB-12 (CHECK on `sales.order_status`)**: already in `migrations/004_sales_module.sql` as `ck_sales_order_status` (`IN ('placed','confirmed','delivered','cancelled')`) and in `models/sale.py`. Nothing to add. Note that migration 004 has not been run on any Postgres database yet.
- **DB-11 (`record_logs` accepts `sale` and `sale_payment`)**: `models/record_log.py` has `entity_type` as `VARCHAR(20)` with no CHECK constraint, and no migration adds one. Both values fit. The live database's `record_logs` DDL was **not** inspected in this change (no live connection was made).

## Verification

- `.venv/Scripts/python.exe -m pytest tests/test_sales_detail_api.py tests/test_sales_create_api.py tests/test_sales_list_api.py tests/test_sales_foundation.py`: 66 passed (SQLite).
- **Not run:** the full backend suite (earlier sessions recorded many unrelated failures), and anything on PostgreSQL. The `FOR UPDATE` lock is a no-op on SQLite, so the race protection is not tested.
- **Not run:** migration 004 on a local tenant schema (still outstanding from the foundation note).

## Known issues or not done yet

- Cancel is only possible with no payments. There are no refunds in this version (per the spec).
- Payments are allowed on a `delivered` sale when money is still owed (not restricted by the spec).
- Items are replaceable through the API only. The web detail page shows items read-only; no edit UI is built (the spec's FE list does not include one).
- The customer link in the sale detail (Page 4, the customer page) is not built. The detail returns `customer.id`, ready for it.
- Status and payment changes are not blocked by a separate "shift closed" or "day locked" rule (none exists in the spec).
