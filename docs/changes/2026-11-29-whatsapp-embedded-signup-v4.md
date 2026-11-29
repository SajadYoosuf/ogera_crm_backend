# WhatsApp Embedded Signup v4 — backend

**Date:** 2026-11-29
**Branch:** feat/leads-mvp-backend
**Related web note:** `ogera_crm_web/docs/changes/2026-11-29-whatsapp-embedded-signup-v4.md`

## What changed

### `config.py`
Added `meta_es_config_id()` — reads `META_ES_CONFIG_ID` env var (the config id from Meta App Dashboard → WhatsApp → Embedded Signup).

### `schemas/whatsapp_config.py`
Added `EmbeddedSignupRequest` Pydantic model: `{ code: str }` — the authorization code returned by the Meta ES v4 dialog.

### `services/whatsapp_config_service.py`
Added import of `meta_app_id`, `meta_app_secret`, `meta_api_version`, `meta_es_config_id` from `config`.

Added `embedded_signup_connect(db, schema, code, employee_id)`:
1. Exchanges the ES v4 authorization code for a user access token via `GET /oauth/access_token`.
2. Reads the WABA id from `GET /me/whatsapp_business_accounts`.
3. Reads the first phone number id from `GET /{waba_id}/phone_numbers`.
4. Saves everything to `whatsapp_config` with `connection_mode="embedded"`, status `"connected"`.
5. Auto-subscribes the app to the WABA (best-effort: failure is logged but doesn't reject the response).

Raises `HTTPException 400` for a cancelled or invalid code, `503` if `META_APP_ID`/`META_APP_SECRET` are missing, `502` for Meta network errors.

### `routes/whatsapp_config.py`
Added `POST /whatsapp/config/embedded-signup` — requires `whatsapp_settings u`. Accepts `EmbeddedSignupRequest`, delegates to `embedded_signup_connect`, returns `WhatsAppConfigResponse`.

## Access / data impact

- Requires `whatsapp_settings u` permission (same as saving manual credentials).
- Writes to `whatsapp_config`: sets `connection_mode="embedded"`, `phone_number_id`, `waba_id`, `app_id`, `api_version`, `access_token_enc`, `display_phone_number`, `verified_name`, `quality_rating`, `status`, `connected_at`.
- Updates `public.whatsapp_tenant_map` via the existing `_sync_tenant_map` helper.
- No schema migration needed: `connection_mode` column already exists (migration 006).

## Verification

- Code logic reviewed manually.
- TypeScript check on the web side passed (`npx tsc --noEmit`).
- Not tested end-to-end against Meta (requires a live Meta App with Embedded Signup configured and `META_APP_ID`, `META_APP_SECRET`, `META_ES_CONFIG_ID` set).
- Note: before App Review, the ES flow only works for users who have a role on the Meta app (developer, tester, admin).

## Known issues / not done yet

- The user access token from ES v4 is a short-lived token (~1 hour). For production use, the backend should exchange it for a long-lived system user token. This is a Phase 6 follow-up.
- No automated test yet.
