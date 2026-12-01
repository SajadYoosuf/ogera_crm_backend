# Phase 9 verification (backend)

Cross-app note: the web side is in `ogera_crm_web/docs/changes/2026-12-01-phase-9-verification.md`.

## What changed

No code changed in this step. This note records the verification run for the uncommitted Phase 6 to 9 work (products API, contact products, contact activity timeline, stage rules, task filters, tenant seed and branch settings). It is the record of what passed and what failed.

## Access / data impact

None. Tests ran on the in-memory SQLite database from `tests/isolation.py`, which blocks outside connections. No migration or write touched the live PostgreSQL database in `.env`.

## Verification

**Full pytest suite** (`.venv\Scripts\python.exe -m pytest`, 203 s):

- 292 failed, 352 passed, 3 skipped, 2 xfailed.

**Subset by area** (per module, from separate runs):

| Area | Module | Result |
|---|---|---|
| Products API | `test_products_api.py` | 24 passed |
| Product service | `test_product_service.py` | 28 passed |
| Contact interactions and rules | `test_contact_interactions_rules.py` | 23 passed |
| Activity timeline | `test_activity_interactions.py` | 5 passed |
| Stage list | `test_contact_list_stage.py` | 4 passed |
| Team visibility and roles | `test_team_access.py` | 8 failed, 18 passed |
| No-role rules (visibility) | `test_no_role_rules.py` | 5 failed, 10 passed |
| Recent activity | `test_recent_activity.py` | 4 failed, 2 passed |
| Contact creation rules | `test_contact_creation_rules.py` | 11 failed, 5 passed |
| Contacts module | `test_contacts_module.py` | 33 failed, 8 passed |
| Partner stages | `test_partner_stages.py` | 3 failed, 1 passed |
| Contact types | `test_contact_types.py` | 2 failed, 1 passed |
| Task status | `test_task_status.py` | failing (see below) |
| Partner types | `test_partner_types.py` | not completed (see below) |

**Causes seen in the failures** (not fixed in this step):

- `test_contacts_module.py` and `test_contact_creation_rules.py`: contact creation returns 422 `"Lead source id is required"`. Either the rule or the test fixtures are out of date; this has not been decided.
- `test_task_status.py`: `POST /api/v1/contacts/{id}/followups` returns 404. The contact-followups route is not registered on this branch, so the test describes a route that does not exist here yet.
- `test_partner_types.py` was not completed. The shell crashed mid-run (`fork: Permission denied`), so its result is unknown.

## Known issues or not done yet

- 292 backend tests fail. The suite is not green, so the uncommitted work should not be treated as verified.
- Migrations 001, 002 and 003 have not been run twice on a local database (task 9.5). No local database credentials were available in this session. The `.env` database points at the live shared database and must not be used.
- Schema versus migration comparison (task 9.6) is not done, for the same reason.
- The commit (task 9.8) is not done. The worktree mixes several phases' changes and the suite is red, so the split was left for the user to decide.
