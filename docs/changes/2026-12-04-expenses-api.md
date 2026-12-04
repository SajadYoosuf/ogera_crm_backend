# Expense claims API — backend MVP

**Date:** 2026-12-04  
**Area:** Backend (`ogera_crm_backend-leads/`)

## What changed

New module: field-staff expense claim review for managers and admins.

**Files created:**
- `migrations/010_expenses.sql` — DDL for the `expenses` table (one per tenant schema)
- `models/expense.py` — SQLAlchemy `Expense` ORM model
- `schemas/expense.py` — Pydantic request/response schemas (`ExpenseCreate`, `ExpenseRejectRequest`, `ExpenseResponse`, `ExpenseListResponse`)
- `routes/expenses.py` — 4 endpoints (list, detail, approve, reject)

**Files edited:**
- `routes/__init__.py` — added `expenses_router` import and `__all__` entry

**Endpoints added** (all under `/api/v1/expenses`, manager/admin only):

| Method | Path | What it does |
|---|---|---|
| `GET` | `/expenses` | List claims; filterable by status, employee_id, date_from, date_to, skip, limit |
| `GET` | `/expenses/{id}` | Single claim detail |
| `POST` | `/expenses/{id}/approve` | Approve a pending claim; sets reviewed_by + reviewed_at |
| `POST` | `/expenses/{id}/reject` | Reject with a required note; sets reviewed_by + reviewed_at |

## Access / data impact

- All 4 endpoints are gated by `require_admin_or_manager`. Sales executives and other roles receive 403.
- The migration must be run per tenant schema before the endpoints can respond correctly.
- No existing data is altered.

## Verification

- Imports verified by running `python -c "from routes.expenses import router"` (see pre-commit gate).
- No test suite exists yet for this module; endpoint behaviour has not been exercised against a live DB.

## Known issues / not done yet

- `POST /expenses` (employee claim submission) is not built — deferred until Flutter flow is confirmed.
- `bill_photo_url` is stored as a plain text field; no upload endpoint or access-control check exists yet.
- Push notification to employee on reject is not implemented (`NOTIFICATIONS_ENABLED` is false across the app).
