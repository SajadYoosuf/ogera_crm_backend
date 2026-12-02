# Contact Sales History — Backend

**Date:** 2026-12-02  
**Scope:** `ogera_crm_backend-leads/`  
**Related web note:** `ogera_crm_web/docs/changes/2026-12-02-contact-sales-history.md` (to be written with FE work)

---

## What changed

- **`schemas/sale.py`** — Added `ContactSalesSummary` and `ContactSalesResponse` models for the new endpoint.
- **`services/sale_service.py`** — Added `list_sales_for_contact(db, contact_id)`: queries up to 50 sales for a contact (newest first), computes a summary (count, lifetime value, outstanding balance), and returns a `ContactSalesResponse`. Reuses the existing `_joined()`, `_PAID_SUBQUERY`, `_items_summaries()`, `payment_status()`, and `balance_due()` machinery.
- **`routes/contacts.py`** — Added `GET /contacts/{contact_id}/sales` endpoint. Guarded by `get_live_contact()` (same 404 guard as `/timeline`, `/stage`). Protected by the router-level `Depends(get_current_user)`.

## Access / data impact

- Access control is inherited from `get_live_contact()`: staff can only fetch sales for contacts they can already see (assigned to or created by them). No new access rules introduced.
- Read-only endpoint. No writes.

## Verification

- `pytest tests/test_contact_sales_api.py tests/test_contact_sales_tenant_pg.py`
  → **24 passed, 2 skipped in 6.02s** (SQLite in-memory; PG tenant tests skip without TEST_POSTGRES_URL).
  Tests cover:
  - Auth, 404 (nonexistent + deleted), empty state, response shape
  - Money fields (paid / partial / unpaid), summary aggregates, newest-first ordering
  - Cross-contact isolation, overpaid edge case, cancelled sale, items_summary multi-line, mixed outstanding
  - **RBAC**: admin → any contact; manager → any contact; staff → own (200), other staff (403),
    unassigned (403), reassigned-away loses access (403), 403 body leaks no sales data
  - **Tenant (PG)**: `test_contact_sales_tenant_pg.py` — tenant B's JWT cannot read tenant A's contact; runs when `TEST_POSTGRES_URL` is set
- Bug found and fixed: endpoint was missing `ensure_can_work_contact` — staff could read any contact's sales. Fixed alongside the tests.
- Import chain verified: `python -c "import main"` — silent.
- BE-5 dev-server smoke test not yet run (requires live Postgres). To be done before merging.

## Known issues or not done yet

- No automated tests (backend has no test suite yet).
- Frontend implementation (FE-1 through FE-5) is a separate PR.
