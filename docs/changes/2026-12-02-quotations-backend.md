# Backend: Consumer Quotation Feature — Initial Implementation

**Date:** 2026-12-02  
**Branch:** feat/sales-lifecycle-refactoring  
**Spec:** docs/quotations-consumer-spec.md

---

## What changed

### New files

| File | Description |
|---|---|
| `migrations/006_quotations.sql` | Additive SQL migration for `quote_sequences`, `quotations`, `quotation_items` tables with indexes and check constraints. Idempotent (`IF NOT EXISTS`). |
| `models/quote_sequence.py` | `QuoteSequence` ORM model — per-year counter for `QT-YYYY-NNNN` allocation. |
| `models/quotation.py` | `Quotation` ORM model — full lifecycle (draft → sent → accepted/rejected), timestamps, money totals, `sale_id` FK. |
| `models/quotation_item.py` | `QuotationItem` ORM model — price-snapshot line items with `sort_order`. |
| `schemas/quotation.py` | Pydantic request and response schemas: `QuotationCreate`, `QuotationUpdate`, `QuotationReject`, `QuotationResponse`, `QuotationListItem`, `QuotationListResponse`. |
| `services/quote_number.py` | `next_quote_no(db, year)` — allocates the next sequence number with `SELECT … FOR UPDATE` to prevent gaps. |
| `services/quote_access.py` | Access rules: heads (admin/manager) see all; staff see quotes they created or on assigned contacts. 404-not-403 for denied single-quote reads. |
| `services/quote_service.py` | Business logic: `create_quote`, `update_quote`, `send_quote`, `accept_quote`, `reject_quote`, `delete_quote` (soft), `convert_to_sale`, `list_quotes`, `build_quote_response`. Stage moves (`_move_contact_stage`) run inside the quote transaction. |
| `services/quote_pdf.py` | Stub — raises `NotImplementedError`. MVP PDF is handled by the Next.js API route; this stub exists for the future mobile/server-side PDF. |
| `routes/quotations.py` | FastAPI router at `/api/v1/quotations`. All 10 endpoints from the spec, including the 501 stub for `/pdf`. |

### Modified files

| File | Change |
|---|---|
| `models/__init__.py` | Registered `QuoteSequence`, `Quotation`, `QuotationItem`. |
| `routes/__init__.py` | Registered `quotations_router` and added it to `__all__`. |

---

## API endpoints added

```
POST   /api/v1/quotations                   Create draft (staff: own contacts only)
GET    /api/v1/quotations                   List quotes (staff: own+assigned; head: all)
GET    /api/v1/quotations/{id}              Get quote with items
PATCH  /api/v1/quotations/{id}              Edit draft (items, notes, valid_until)
DELETE /api/v1/quotations/{id}              Soft-delete a draft (status = deleted)
POST   /api/v1/quotations/{id}/send         Draft → Sent
POST   /api/v1/quotations/{id}/accept       Sent → Accepted + contact moves to won
POST   /api/v1/quotations/{id}/reject       Sent → Rejected + contact stays in negotiation
POST   /api/v1/quotations/{id}/convert-to-sale  Accepted → creates a Sale row
GET    /api/v1/quotations/{id}/pdf          501 stub (use Next.js route for MVP)
```

---

## Access / data impact

- **No live-data changes.** The migration SQL is not auto-run; it must be executed manually against the target schema by a developer.
- Access follows the same 404-on-denied pattern as `services/sales_access.py`.
- Stage moves write to `lead_stage_log` and `record_logs` inside the quote transaction — same as `routes/contacts.py set_contact_stage`.

---

## Verification

- **Import check passed:** all new modules imported cleanly under the venv (`python -c "from routes.quotations import router; import routes"`).
- **Existing tests:** `tests/test_sales_create_api.py`, `test_sales_foundation.py`, `test_sale_pipeline_prompt.py`, `test_contact_sales_api.py` — **73 passed, 0 failed** after the change.
- **Migration SQL:** reviewed for correctness against 004_sales_module.sql; not run against live DB.
- **No quotation-specific tests written yet** — to be added in the next task.

---

## Known issues / not done yet

- No dedicated test file for quotation endpoints (`tests/test_quotations_api.py`).
- FastAPI `/pdf` endpoint returns 501; the Next.js route must handle PDF generation for MVP.
- `convert_to_sale` uses the contact/employee's `branch_id` for `sale_no` allocation; if neither has a branch, it raises 422. This is acceptable for MVP.
- Expiry derived at read time only (no background job). Spec §13 notes this is by design.
- `QuotationUpdate.valid_until = None` does not clear an existing date (it is treated as "not provided"). A future patch can add an explicit null-clear mechanism.
