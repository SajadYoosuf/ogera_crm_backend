# Sales module: shared foundation

Change note: this file. Web side: [../../../ogera_crm_web/docs/changes/2026-12-01-sales-module.md](../../../ogera_crm_web/docs/changes/2026-12-01-sales-module.md)

Update: the list route is built. See [2026-12-01-sales-register-list.md](2026-12-01-sales-register-list.md). The "No routes yet" notes below describe the foundation only.

## What changed

Foundation only. No sales routes yet; those come in the next section of the sales plan.

- `migrations/004_sales_module.sql` (untracked draft, now the sales migration): creates `sales`, `sale_items`, `sale_payments`, `sale_sequences` and their indexes in one tenant schema. Idempotent (`IF NOT EXISTS`), one transaction, additive only. Payment status is not stored; it is derived from `total_amount` minus the payments.
- `migrations/004b_contacts_phone_unique.sql` (untracked, not run anywhere): unique partial index on `contacts.phone_key` for live contacts. Gated on the duplicate check below.
- `models/sale.py`, `models/sale_item.py`, `models/sale_payment.py`, `models/sale_sequence.py` (new): SQLAlchemy models for the four tables, with the same CHECK constraints as the migration. `Sale.items` and `Sale.payments` cascade on delete. Registered in `models/__init__.py`.
- `services/money.py` (new): all money arithmetic in `Decimal`, rounded to 2 places (ROUND_HALF_UP). Floats go through `str()`. Helpers: `to_money`, `line_total`, `sale_totals`, `sum_money`, `balance_due`, `payment_status` (`unpaid` / `partial` / `paid`).
- `services/sales_access.py` (new): the one place for sales role scope. Admin and manager see every branch. Staff see only sales that are in their own branch AND created by them; staff with no branch see nothing. Outside scope returns 404 so existence is not revealed. Helpers: `apply_sales_scope`, `can_view_sale`, `ensure_can_view_sale`, `ensure_can_edit_sale`. Staff may edit only what they can see.
- `tests/test_sales_foundation.py` (new): 24 tests for money rules, scope rules, and the models (SQLite, sales tables only).

## Access / data impact

- No existing table is changed. The migration only adds tables and indexes.
- Nothing was run against the live database by this change. The live check below was read-only.
- Sales visibility rule is defined here and will be used by every sales route.

## Live data check (read-only)

Run against live `ventino.contacts` (live = `deleted_at IS NULL`, non-empty `phone_key`):

- Duplicate `phone_key` groups: **0**. So migration 004b can be applied to live without the unique index failing, once approved.
- Other tenant schemas on the live DB: `ajmi_puttopodi`, `nexus_demo`, `ventino`. Only `ventino` was checked.

## Verification

- `pytest tests/test_sales_foundation.py`: 24 passed (SQLite).
- Full backend suite, clean HEAD export: 292 failed, 354 passed, 3 skipped, 2 xfailed. Working tree with this change: 295 failed, 375 passed. The 3 extra failures are order-dependent: `tests/test_reassigned_followup_visibility.py` fails in the full run but passes alone and with `tests/test_sales_foundation.py`. Not yet traced to a root cause. Most of the 292 baseline failures are pre-existing (for example `tests/test_team_access.py` reads `role`, but the API returns `role_slug`).
- Web unit tests: 226 of 227 pass. The one failure is in `tests/components/lead-settings-tabs.test.tsx`, unrelated to sales; not yet checked against HEAD.
- **Not verified:** `migrations/004_sales_module.sql` has not been run on any Postgres database. The local Postgres 18 server is running, but the project's local credentials were rejected. Needs a local tenant schema run before live.

## Known issues or not done yet

- Migration 004 has not been run locally or on live. Live needs explicit approval and a backup (per `migrations/004_sales_module.sql` header).
- Migration 004b is not applied anywhere.
- No routes yet (`/sales`). Access helpers are unit-tested but not yet called by a route.
- The spec pages referenced by the sales plan (table definitions for Pages 2 and 3) were not in the request; the migration draft was used as the schema.
- Write rules for staff are the same as read rules (own branch and own sales). Confirm when routes land.
