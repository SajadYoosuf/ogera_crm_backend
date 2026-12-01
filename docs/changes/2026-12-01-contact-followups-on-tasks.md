# Contact follow-ups on the Tasks page (backend)

Web counterpart: [ogera_crm_web/docs/changes/2026-12-01-contact-followups-on-tasks.md](../../../ogera_crm_web/docs/changes/2026-12-01-contact-followups-on-tasks.md)

## What changed

- `GET /lead-tasks` (`routes/lead_tasks.py`) now returns follow-ups on **contacts** as well as on leads. Before, it filtered to `entity_type == "lead"`, so contact follow-ups never reached the Tasks page.
- Contact rows carry `entity_type: "contact"`, `contact_name` and `contact_phone`. `lead_name` and `lead_phone` are filled with the contact's name and phone too, so the table renders both kinds the same way. `lead_status` is `null` for contact rows.
- Visibility for staff on contact rows follows the contact list rule: the contact is assigned to them or created by them, or they hold an open task on it. Heads see all, and `assigned_to` filtering still applies to both kinds.
- `contact_type=lead` now matches only lead rows with no linked contact. Contact rows never match it.
- Search (`q`) matches the contact's name and phone for contact rows and the lead's for lead rows.
- Bucket counts (`summary`) and paging use the same filters as before, now including contact rows.

## Access / data impact

- Staff who hold a contact follow-up now see it on `/lead-tasks`, if the contact is visible to them under the rule above.
- No schema change, no migration, no new tables. Uses existing `interactions` and `contacts` rows.

## Verification

- Ran: `routes/lead_tasks.py` imports cleanly under the project venv.
- Not run clean: the branch's test suite has failures that are unrelated to this change. For example `test_lead_tasks.py` fails at import (`send_due_now` missing from `services.followup_reminders`), and `test_task_status.py` tests the legacy `/api/v1/tasks` endpoint. I did not run a test that exercises contact rows in `/lead-tasks`; none exists yet.

## Known issues or not done yet

- No test covers contact rows in `/lead-tasks` yet (staff visibility, search, counts).
- Step 4.5 (the index from step 2.17) has not been checked.
