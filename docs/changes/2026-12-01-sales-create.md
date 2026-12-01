# New sale: create, customer lookup, restore

Change note: this file. Web side: [../../../ogera_crm_web/docs/changes/2026-12-01-sales-new-form.md](../../../ogera_crm_web/docs/changes/2026-12-01-sales-new-form.md)

Builds on [2026-12-01-sales-module.md](2026-12-01-sales-module.md) (tables, money, scope) and [2026-12-01-sales-register-list.md](2026-12-01-sales-register-list.md).

## What changed

- `routes/sales.py`:
  - `GET /sales/customer-lookup?phone=` returns `none`, `contact` (customer card), `lead` (open lead card) or `deleted_contact`.
  - `POST /sales` creates a sale (201). A repeated `idempotency_key` returns the existing sale with `replayed: true`.
  - `POST /sales/customers/{id}/restore` restores a soft-deleted customer. Managers and admins only.
- `services/customer_resolution.py` (new): phone matching on `phone_key`; priority live contact > open lead > deleted contact. Creates a consumer contact in the sale's branch, owned by the seller, when nothing matches. Converts an open lead in the same transaction. Restore writes a `record_logs` row.
- `services/sale_create_service.py` (new): validates lines and payments, resolves the customer, allocates the sale number from `sale_sequences` (row lock), inserts sale, items, payments and a `record_logs` row, and commits once. Sale number format: `YYYY-B<branch id, 3 digits>-<5-digit counter>`, e.g. `2026-B001-00001`.
- `services/lead_service.py`: `convert_lead` no longer commits. It flushes, and the caller commits. `routes/leads.py` now commits after the call, with the same 503 handling as before.
- `schemas/sale.py`: request and response shapes for lookup, create and the create response.
- `migrations/004c_contacts_phone_key_backfill.sql` (new, not run): DB-10. A read-only report query, then a backfill that touches only rows whose `phone_key` is not the last 10 digits.
- `tests/test_sales_create_api.py` (new): 21 tests covering lookup, create, the lead conversion, branch and backdate rules, validation, idempotency, and deleted-customer blocking and restore.

## Access / data impact

- Staff can create sales only in their own branch, and only as themselves. Managers and admins can use any branch and backdate `sold_at`.
- A new customer is created with `created_by` and `assigned_to` set to the seller.
- **Lookup is not branch-scoped.** Any signed-in employee who types a phone number sees the customer's name, branch, owner, last purchase date and open balance, even for another branch. This follows the spec ("searches live contacts and open leads") but it is a visibility decision. Confirm it before release.
- Nothing was run against the live database. Migrations `004b` and `004c` must be run only after the duplicate check and a backup, with approval.

## Verification

- `pytest tests/test_sales_create_api.py`: 21 passed (SQLite).
- `pytest` on sales foundation, sales list, leads MVP, lead access, lead pipeline edge cases, contacts module, double submit and lead tasks: no new failures against a clean HEAD export (83 failing now, 84 on HEAD). The failures are pre-existing (for example the lead-task and timeline suites).
- **Not verified:** migration `004_sales_module.sql` has not been run on Postgres. The SQLite tests do not cover the partial unique index or `FOR UPDATE` locking. The concurrent-create path (BE-15) is written but not tested.

## Known issues or not done yet

- Discount reasons are kept in the sale's `notes` text. There is no column for them yet.
- The API accepts several payments; the web form sends one.
- The `replayed` response reports `customer_match: "contact"` as a placeholder.
- Sale detail (Page 3) does not exist yet. The web form redirects to the register with a saved banner.
- Migration 004b (unique live phone index) is not applied. Run the duplicate check first.
