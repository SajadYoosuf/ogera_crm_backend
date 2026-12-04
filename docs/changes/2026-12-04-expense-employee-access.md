# Expense Module — Employee access + create endpoint

## What changed

**Modified file:** `routes/expenses.py`

- Removed the router-level `dependencies=[Depends(require_admin_or_manager)]` gate.
  All endpoints now require only a valid JWT (router-level `Depends(get_current_user)`).
- Added `POST /expenses` — any authenticated employee can submit a new claim under
  their own `employee_id`. Title is trimmed; category is validated against the allowed set.
- `GET /expenses` — staff (non-head roles) are automatically scoped to their own claims
  regardless of any `employee_id` filter sent. `pending_count` is also scoped to their
  own pending claims. Heads (admin, manager) continue to see all claims and can filter
  by `employee_id`.
- `GET /expenses/{id}` — staff may only fetch a claim belonging to themselves (403 otherwise).
- `POST /expenses/{id}/approve` and `POST /expenses/{id}/reject` — explicit 403 for
  non-head roles, replacing the previous implicit router-level gate.

No schema changes (`schemas/expense.py` already had `ExpenseCreate`).
No wiring changes (`routes/__init__.py` and `main.py` already included `expenses_router`).

## Access / data impact

- Staff employees can now reach `GET /expenses` and `POST /expenses` — they were previously
  blocked entirely by the manager/admin gate.
- Staff still cannot see any other employee's claims; the server enforces this for every
  read path.
- No database schema changes; the `expenses` table is unchanged.
- Live data: no rows written or deleted; existing approved/rejected rows are unaffected.

## Verification

- Python AST parse of `routes/expenses.py`: OK.
- Static analysis confirms correct imports (`HEAD_OFFICE_ROLES`, `get_current_user`,
  `get_tenant_db` from `auth`) and all 9 expected functions present.
- Full server startup and integration tests not run (no local test database in this session).

## Known issues / not done yet

- Bill photo upload (`bill_photo_url`) is accepted as a plain URL string but no upload
  endpoint exists. The field is optional; the Flutter / web form can pass `null` for now.
- The web "My Expenses" page (`src/app/dashboard/my-expenses/page.tsx`) and
  `NewExpenseModal` are not yet built — this backend change unblocks them.
  See web change note: `ogera_crm_web/docs/changes/2026-12-04-expense-module-web.md`.
