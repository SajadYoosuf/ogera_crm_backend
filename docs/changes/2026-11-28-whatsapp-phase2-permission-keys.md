# WhatsApp Phase 2: access by the `whatsapp_settings` permission

Date: 2026-11-28. Branch: `feat/leads-mvp-backend`. Plan: `../docs/whatsapp-migration-plan.md` (workspace),
Phase 2. Web side: `ogera_crm_web/docs/changes/2026-11-28-whatsapp-phase2-permission-keys.md`.

## What changed

- `services/permissions.py` is back (the same file `e1c37f1` removed): `can(employee, module, action)` and
  the `require_permission(module, action)` dependency. They read the role's permission map that `auth.py`
  already caches on the employee at login.
- `routes/whatsapp_config.py` and `routes/whatsapp_templates.py` check the role's `whatsapp_settings`
  permission instead of the admin/manager role name:

  | Letter | Connection (`/whatsapp/config`) | Templates (`/whatsapp/templates`) |
  |---|---|---|
  | r | view | list, view one |
  | c | — | save a new draft |
  | u | save, test, subscribe, rotate verify token | edit, send to Meta, sync |
  | d | disconnect | delete |

  It is separate from `integrations`, which stays for API keys.
- `POST /leads/{id}/send-whatsapp` (the lead "WhatsApp" button) now checks `ensure_can_work_lead`, as the inbox
  reply already did. Before, staff could send the welcome to any lead id.
- Unchanged: the inbox (`/whatsapp-inbox/*`, `/leads/{id}/whatsapp-messages`, `/whatsapp-reply`) stays open to
  every signed-in user and is limited to the leads they can work; admins and managers see all.

## Access / data impact

- **ventino:** no change for anyone. Admin and manager already have `whatsapp_settings: crud` (migration 006);
  other roles have no key, so they keep no access to WhatsApp settings.
- A role's access can now be changed in Settings → Team → role permissions ("WhatsApp settings" row on the web).
- **nexus_demo:** its roles have no `whatsapp_settings` key (migration 006 was not run there), so after deploy
  its admin and manager get 403 on WhatsApp settings and templates. To give them access, run on live
  (the column is `json` there, not `jsonb` as on ventino, so the cast is needed; not run by the agent):

  ```sql
  UPDATE nexus_demo.roles
     SET permissions = (permissions::jsonb || '{"whatsapp_settings":"crud"}'::jsonb)::json
   WHERE slug IN ('admin', 'manager');
  ```

- **Migration 006, step C1 changed:** the one-line `roles.permissions || …::jsonb` update failed on nexus_demo
  (its column is `json`, and `json` has no `||`). C1 is now a `DO` block that reads the column type and updates
  it as `jsonb` or `json`, keeping the type. ventino is `jsonb`, so its result is unchanged; re-running the file
  there is harmless. Running `006_whatsapp_and_tags.sql` on nexus_demo now passes C1.

## Verification

- `tests/seed_data.py`: admin and manager get `whatsapp_settings: crud`, as 006 gives production.
- New tests: a manager whose role lacks the key is refused (403) although manager is a head role; a sales role
  given `r` can view the connection but not save, rotate or disconnect; a role with `ru` can save but not
  disconnect; templates `r` can list but not create (`c`) or sync (`u`); staff get 403 on the welcome button
  for a lead assigned to someone else, and nothing is sent.
- All WhatsApp tests: 113 passed. Full suite on SQLite: 428 passed, 164 failed, 2 xfailed: the same 164
  failures as the run before this change (`3c68c5d`), none new; the 4 extra passes are the new tests.
- Not done: nothing run on the live database; not tried in a browser against a running backend.

## Known issues or not done yet

- Staff have no read-only list of approved templates yet; it comes with the template picker (Phase 4).
- Numbers with no lead (contact-only or unknown) in the inbox: Phase 3.
