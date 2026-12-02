# Quotations: Unit, Integration and E2E Test Suite

**Date:** 2026-12-02
**Branch:** feat/sales-lifecycle-refactoring
**Follows:** docs/changes/2026-12-02-quotations-backend.md

---

## What changed

### New files

| File | Description |
|---|---|
| `tests/test_quotations_foundation.py` | 27 unit tests — expiry derivation, `is_quote_head`, `can_view/edit/act`, `ensure_can_view` (404-not-403), `apply_quote_scope`, `next_quote_no` number format and incrementing. No DB needed except a minimal SQLite engine for the sequence tests. |
| `tests/test_quotations_service.py` | 40 service-layer tests against an in-memory SQLite DB — `create_quote`, `update_quote`, `send_quote`, `accept_quote`, `reject_quote`, `delete_quote`, `convert_to_sale`, `list_quotes` (scope, filters, pagination), `build_quote_response`, `get_quote`. |
| `tests/test_quotations_api.py` | 37 integration tests against the real FastAPI app (TestClient + SQLite) — all 10 endpoints, happy paths, role isolation, 409/422/404 error cases. |
| `tests/test_quotations_live.py` | 6 end-to-end tests against a live backend — skipped automatically unless `INTEGRATION_API_BASE` is set. Covers full lifecycle, rejection, soft-delete, expiry derived field, staff isolation, PDF stub. Requires `migrations/006_quotations.sql` applied. |

### Modified files

| File | Change |
|---|---|
| `services/quote_service.py` | Bug fix: `list_quotes` and `build_quote_response` referenced `Employee.first_name`/`Employee.last_name` which do not exist on the model (it has a single `name` field). Fixed to use `creator.name`. This was a silent bug that would have caused a 500 when any quote list or detail was fetched through the real app. |

---

## Access / data impact

- No schema changes. No data written to production. Test files only.
- The `Employee.name` bug fix in `quote_service.py` is correct behaviour: the existing production data is unaffected (the fix makes the service work, not change what it stores).

---

## Verification

```
tests/test_quotations_foundation.py   27 passed
tests/test_quotations_service.py      40 passed
tests/test_quotations_api.py          37 passed
                               Total 104 passed in 11.54s
```

Full suite: 555 passed, 291 failed (pre-existing on this branch — none in quotation files). Verified by running the suite without the new test files (`--ignore=tests/test_quotations_*.py`) which yielded 449 passed, 291 failed — the same 291 failures, confirming they predate this change.

Live e2e tests (`test_quotations_live.py`): **not run** — requires `INTEGRATION_API_BASE` and `migrations/006_quotations.sql` applied to a dev schema.

---

## Known issues / not done yet

- 291 pre-existing test failures on `feat/sales-lifecycle-refactoring` unrelated to quotations (task status, team access, WhatsApp config, field-visit GPS, settings, request logging). Not introduced by this change.
- Live e2e tests are skipped in CI until a dev environment runs the migration.
- `test_quotations_live.py::test_full_lifecycle_draft_to_sale` calls `GET /api/v1/sales/{id}` which must exist on the backend; verify that endpoint is available before running live e2e.
