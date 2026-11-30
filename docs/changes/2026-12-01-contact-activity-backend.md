# Contact activity backend (Phase 2)

Date: 2026-12-01
Scope: backend only. The web work starts in Phase 3.

## What changed

- **Shared timeline.** New `services/timeline_service.py` with `build_timeline(db, entity_type, entity_id)` and `label_for(entity_type, action)`. The lead timeline (`routes/lead_interactions.py`) and the contact timeline (`routes/contacts.py`) both call it. The duplicated label map and row-building code are removed. `services/dashboard_service.py` now takes labels from `label_for`.
- **Contact timeline.** `GET /contacts/{id}/timeline` uses `build_timeline`. Access is still `ensure_can_work_contact`.
- **Reschedule rule.** `PATCH /contacts/{id}/interactions/{iid}/reschedule` is now allowed for the assignee, the creator, and heads. New helper `ensure_can_reschedule_contact_task` in `services/lead_access.py`. Before, the creator was refused unless they were also the assignee.
- **Contact list visibility.** `contact_query` in `routes/contacts.py` adds `Contact.id IN (open task contact ids for this user)` for non-head users. A staff member sees a contact while they hold an open (not completed) task on it, and it drops out when the task is completed. The same query feeds the list, count and export. `open_task_contact_ids_for` already existed in `services/lead_access.py`.
- **Indexes in the model.** `models/interaction.py` declares `idx_interactions_entity_kind (entity_type, entity_id, kind)` and `idx_interactions_assignee_status (assigned_to, status)`.
- **Migration.** `migrations/002_contact_interactions.py`. Idempotent (`ADD COLUMN IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS`). Dry run by default. It refuses to apply if `lead_stage_log.contact_id` is missing, and asks for migration 001 first.
- **Tests.** New `tests/test_contact_interactions_rules.py` (23 tests). Covers logging, timeline access, task planning, completing with an outcome (and the matching log), reschedule by assignee, creator and head, reassign and delete (head only), stage changes with the reason rule and their log rows, and list visibility from open tasks.
Endpoints that already existed and were checked against the plan, not changed: `GET/POST /contacts/{id}/interactions`, `POST .../interactions/log`, `POST .../interactions/task`, `PATCH /contact-interactions/{iid}`, `PATCH .../reassign`, `DELETE .../interactions/{iid}`, `GET/POST /contacts/{id}/stage`. `routes/contact_interactions.py` is registered in `routes/__init__.py` and `main.py`.

## Access / data impact

- Staff now see contacts they hold an open task on, in the list, count and export. Heads are unchanged.
- The creator of a contact task can reschedule it even when someone else is the assignee.
- The migration adds columns only if missing and adds two indexes. No data is changed. It has not been run against any database.

## Verification

- New test file: 23 tests, all passing on an in-memory SQLite app.
- Related files `test_leads_mvp.py`, `test_lead_tasks.py`, `test_lead_access.py`, `test_activity_interactions.py` were run. Failures there come from code outside this change: `test_lead_access.py` posts to a removed `/contacts/{id}/activities` route; `test_lead_tasks.py` imports `send_due_now`, which no longer exists; lead creation logs "Could not refresh instance" in `lead_service.create_lead`.
- `test_contacts_module.py`, `test_contact_types.py`, `test_contact_creation_rules.py` and `test_contact_list_stage.py` fail with `no such table: public.employee_tenant_map`. Their own engine setup does not map the `public` schema; this is not from the changes here.
- The migration was not run. Only a dry-run shape was reviewed.
- Commit state: 23 of 23 passing in the live worktree and on a clean HEAD copy with only this change (`tests/test_contact_interactions_rules.py`). The new tests find the login route at `/api/v1` or at the root, so they run under either harness.

## Known issues or not done yet

- Reassign and delete are head only (admin and manager), via `ensure_is_head`, as the plan asked. The feature-switch rule (`leads.manage_others`) is not used on these routes.
- The plan names `assignee_id`. The table column is `assigned_to`; the code and the migration use `assigned_to`.
- The plan asks for pytest coverage per rule. Tests here cover the rules above. Log entries written when a task is rescheduled or reassigned are not checked.
- `routes/auth.py` is not part of this commit. Its `effective_permissions` call fix is not needed in the committed tree.
