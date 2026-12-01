# Sales register: list API (GET /sales)

Change note: this file. Web side: [../../../ogera_crm_web/docs/changes/2026-12-01-sales-register-list.md](../../../ogera_crm_web/docs/changes/2026-12-01-sales-register-list.md)
Builds on: [2026-12-01-sales-module.md](2026-12-01-sales-module.md) (tables, money rules, access rules).

## What changed

- `routes/sales.py` (new): `GET /api/v1/sales`. Query params: `branch_id`, `order_status`, `payment_status`, `source`, `from`, `to` (IST dates, inclusive), `q`, `sort_by` (`sold_at` | `total_amount`), `sort_dir` (`asc` | `desc`), `page` (1-based), `limit` (1–100, default 20). Registered in `routes/__init__.py`.
- `services/sale_service.py` (new): the query. Payment total is a `LEFT JOIN` on a `SUM(amount)` subquery over `sale_payments`. Payment status is computed in SQL with the same rule as `services/money.py` (`paid` / `partial` / `unpaid`), so the filter and the row always agree. Scope comes from `apply_sales_scope` in every query. `total` is counted with the same filters.
- `schemas/sale.py` (new): response shapes. Money is a 2-place decimal string.
- `tests/test_sales_list_api.py` (new): 12 tests through the real app (SQLite): scope for staff and admin, branch filter ignored for staff, each filter, search, money fields, items summary, sorting, paging, date range, validation, sign-in required.

Response: `{ items, total, page, limit }`. Each item has `id`, `sale_no`, `sold_at`, `source`, `order_status`, `customer {id, name, phone}`, `branch {id, name}`, `created_by {id, name}`, `items_summary`, `item_count`, `total_amount`, `paid_amount`, `balance_due`, `payment_status`, `cancel_reason`.

Decisions made here (not in the written spec):

- Sorting is server-side (`sort_by`, `sort_dir`), so it works across pages. Default is newest sale first.
- The `q` search matches the sale number, the customer name, and the phone. A phone match on `phone_key` is used only when the term is made of phone characters, so `P-001` does not match every number containing `001`.
- `from` and `to` are read as IST days (UTC+05:30), not the server's zone.

## Access / data impact

- Read-only. No table is changed and no data is written.
- Staff: sees only sales in their own branch that they created (same rule as `services/sales_access.py`). Admin and manager see all branches. A staff `branch_id` is ignored, so it cannot widen scope.
- Uses the existing sales tables from `migrations/004_sales_module.sql`. Nothing new to run for this change.

## DB indexes (DB-4)

No new migration. Migration 004 already creates every index the list needs:
`idx_sales_branch_sold_at (branch_id, sold_at DESC)`, `idx_sales_order_status`, `idx_sales_source`, `idx_sales_created_by`, `idx_sale_payments_sale_id`.

## Verification

- `.venv/Scripts/python.exe -m pytest tests/test_sales_list_api.py tests/test_sales_foundation.py`: 36 passed (SQLite).
- Full backend suite: 389 passed, 293 failed, 3 skipped, 2 xfailed. The failures are in modules this change does not touch (for example `test_recent_activity`, `test_task_status`, `test_team_access`, `test_partner_types`). The recent-activity failure is a contact-id parsing error in that route. A clean HEAD comparison was not re-run in this session.
- **Not verified:** the query has not been run on PostgreSQL. The SQL uses standard constructs (`CASE`, `COALESCE`, subquery `LEFT JOIN`), but the date filter and `ILIKE` behaviour are only checked on SQLite.

## Known issues or not done yet

- Create (`POST /sales`) and detail (`GET /sales/{id}`) are not built. The web links to `/dashboard/sales/new` and `/dashboard/sales/[id]`, which do not exist yet.
- `q` on PostgreSQL uses `icontains` (ILIKE); a 120-character limit applies.
- Migration 004 has not been run on any Postgres database (see the foundation note).
