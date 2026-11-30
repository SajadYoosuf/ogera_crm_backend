# Auth messages, login length and reset enumeration (backend)

Date: 2026-11-30
Cross-app note: `ogera_crm_web/docs/changes/2026-11-30-auth-messages-and-reset.md`

## What changed

- `auth.py`: token errors now say "Please sign in again." (were "Authentication required" and "Invalid token"). Expired session → "Your session has expired. Please sign in again." DB unavailable → "Server unavailable, please retry in a moment."
- `routes/auth.py`:
  - Login no longer applies the 6–15 character policy. The password field accepts up to 1024 characters, so a user with a longer password is not locked out and the login screen never shows the policy message.
  - Deactivated account on login → "Your account has been deactivated. Please contact your administrator." (same wording as `/auth/me`).
  - Current-password fields on change-password and profile update accept any length up to 1024. The new-password policy (6–15) is unchanged.
- `routes/password_reset.py`:
  - `POST /auth/password-reset/request` returns the same 200 response for an unknown or inactive email as for a real account, and sends no mail in that case. The 404 "No active account uses this email." is removed.
  - `POST /auth/password-reset/verify` returns the wrong-code 400 for an unknown or inactive email.
- `routes/platform_auth.py`, `services/platform_auth.py`: wording aligned with tenant login ("Invalid email or password", "Please sign in again.").
- `middleware.py`: request logs also hide `current_password`, `new_password`, `reset_token` and `code`.
- Tests: `tests/test_auth.py` and `tests/test_password_reset.py` updated to the new wording and behaviour.

## Access / data impact

- No change to who can sign in, roles, tenant routing or stored data.
- Reset: an attacker can no longer list which emails have accounts through `/request` or `/verify`.
- No migration.

## Verification

- Ran with a scratch-only pytest plugin (outside the repo) that mounts the routers at unversioned paths, because the committed `main.py` mounts them only under `/api/v1`: `tests/test_auth.py`, `test_password_reset.py`, `test_employee_passwords.py`, `test_isolation.py`, `test_platform_tenants.py`, `test_request_logging.py` → 54 passed on SQLite.
- `tests/test_api_v1.py`: 4 passed; 1 failed only because the scratch plugin exposes root paths that the test expects to be 404. Not a product failure.
- Not run: Playwright e2e (see Known issues), integration suite (reads the live database), Postgres tenant isolation run.

## Known issues or not done yet

- Routing: `main.py` mounts routers only under `/api/v1`, while `tests/` and the older mobile app call unversioned paths. Tests need updating or the unversioned mounts need restoring (decision pending).
- No attempt limit on the 6-digit reset code (10-minute window). Needs a column on `password_reset_codes`, so it needs approval before any live migration.
- No login throttling or lockout.
- Password policy mismatch: backend 6–15, employee form 8+ (web side).
- The `main.py` global DB handler still says "Database unavailable…"; auth now says "Server unavailable…". Align later.
