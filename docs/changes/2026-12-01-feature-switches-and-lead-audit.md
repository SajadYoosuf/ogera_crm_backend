# Feature switches, lead audit trail and error handling (backend)

Companion note: `ogera_crm_web/docs/changes/2026-12-01-feature-access-tab.md`.

## What changed

**Feature switches (yes/no per role)**
- New `services/feature_permissions.py`: catalog of switches and the rules for who may change them.
  - `leads.import` — admin only.
  - `leads.bulk_assign`, `leads.export`, `leads.whatsapp_send` — admin or manager may grant to non-head roles.
- Stored as booleans under `roles.permissions["features"]`. The crud grid is unchanged.
- New `routes/role_features.py`:
  - `GET /api/v1/settings/role-features` — admin sees every role except admin; manager sees only non-head roles.
  - `PUT /api/v1/settings/role-features/{role_id}` — refuses admin's row, head roles for manager, and admin-only switches for manager.
- `PUT /roles/{id}` no longer writes the `features` key, so switches change only through the new endpoint.
- Enforced with `require_feature(...)` on: `POST /leads/bulk-assign`, `GET /leads/export`, `POST /leads/{id}/send-whatsapp`, and the import endpoints.

**Admin has every permission**
- `services/permissions.can()` returns True for role slug `admin`. Admin rows store no permissions. Provisioning and the test seed create admin with `{}`.
- `can()` ignores non-string module values, so the `features` object cannot be read as a crud string.

**Scoping and audit**
- Export: non-head callers receive only leads they can see (assigned to them, or with an open follow-up).
- WhatsApp send: caller must pass `ensure_can_work_lead`. The template name is required in the body (`{"template_name": ...}`), not hardcoded.
- Bulk assign:
  - Every target employee must exist, be active and not deleted. Otherwise 422 and nothing is changed.
  - Each assigned lead gets an `assigned` row in `record_logs`.
  - Each target employee (except the actor) gets one notification with the count.
- Import: each imported lead gets a `created` row in `record_logs` (new value `import`). `assign_mode=specific` checks the employee first.

**Duplicates**
- `check_duplicate` now also checks live contacts with the same phone key, in the same tenant schema. Create returns 409 with `code: duplicate_contact`.

**Errors**
- `main.py`: new handlers for `IntegrityError` (409, generic text) and any other `SQLAlchemyError` (503, generic text, traceback logged). `OperationalError` keeps its existing 503 handler.
- Raw SQL text is never returned to the client.

**Hardcoded values removed**
- `lead_inbound.py`: source ids are looked up by slug (`website`, `meta_ads`) from `lead_sources`, not fixed numbers.
- `whatsapp_service.py`: `WHATSAPP_WELCOME_TEMPLATE` defaults to empty. With no template configured, no automatic welcome is sent.
- `business_time.py`: the offset comes from the server's local time zone, not a fixed IST offset. Function names keep the `ist_` prefix.
- Lead score: already removed on this branch (commit 5144b84).

**Tenant seed**
- `tenant_provisioning.py`: Ventino-specific comments removed. Manager starts with its core crud and all manager-grantable switches. Staff start with none.

## Access / data impact

- Staff can no longer bulk-assign, export, send WhatsApp or import unless an admin or manager switches the feature on for their role.
- Existing tenants: `roles.permissions["features"]` is absent, so all switches are off for non-admin roles until set in Settings. Manager loses bulk-assign, export and WhatsApp send until switched on. Run the SQL or use the new tab to restore.
- No schema migration. Admin rows keep any old permission data, which is now ignored.

## Verification

- Backend: `tests/test_lead_feature_permissions.py` — 16 tests. All pass when run alone.
- Backend full suite: 227 passed, 358 failed (was 213 / 352 before this change). See "Known issues".
- Frontend: `tsc --noEmit` and `eslint` on changed files are clean. `vitest`: the two WhatsApp test files were updated to use a non-admin role (see web note). One pre-existing failure remains in `lead-settings-tabs.test.tsx`.
- Not verified: the new Feature Access tab in a running browser.

## Known issues or not done yet

1. **SQLite create-lead flake.** `create_lead` sometimes fails with "Could not refresh instance" on the SQLite test database. It also happens on clean HEAD. When it fires, the shared in-memory connection appears to stay in a bad state, and later tests fail too. Needs a separate fix in the test harness or in the savepoint around notifications.
2. **Webhook URL test** (`test_whatsapp_config.py`) expects `/api/v1/webhooks/whatsapp`, but the webhook is mounted at root by design. Stale test.
3. **Staff UI** still shows Bulk Assign, Export and Send buttons that now return 403 without the switch. Hiding them needs the switches in the login response. Not done.
4. **Manager can still edit crud grid for roles below it** through `PUT /roles/{id}` (existing behaviour). Not changed here.
5. **Scheduler and dedup:** unchanged.
