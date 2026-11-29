# WhatsApp inbox Phase 5: media download, Hostinger caching, and display

**Date:** 2026-11-29
**Branch:** feat/leads-mvp-backend
**Related web note:** `ogera_crm_web/docs/changes/2026-11-29-whatsapp-phase5-media.md`

## What changed

### `config.py`
Added Hostinger file storage configuration helpers:
- `hostinger_api_key()` → `HOSTINGER_API_KEY`
- `hostinger_username()` → `HOSTINGER_USERNAME`
- `hostinger_domain()` → `HOSTINGER_DOMAIN`
- `hostinger_media_path()` → `HOSTINGER_MEDIA_PATH` (default: `wa-media`)
- `hostinger_media_base_url()` → `HOSTINGER_MEDIA_BASE_URL`

Add these five vars to `.env` before the feature is live.

### `services/whatsapp_media.py` (new)
`cache_media(db, msg, wa_creds)` — downloads a WhatsApp media file from Meta and
stores it on Hostinger public_html via TUS 1.0.0:
1. `GET /{api_version}/{media_id}` → resolves the temporary Meta CDN URL.
2. Downloads the bytes from that CDN URL.
3. Calls Hostinger `GET /api/hosting/v1/websites/{username}/{domain}/files/upload-url` → `{url, auth_key, rest_auth_key}`.
4. TUS POST (create) + PATCH (upload bytes) to `public_html/{wa-media}/{media_id}{ext}`.
5. Sets `msg.media_path` to the public URL and flushes.

All errors are swallowed with a warning log so a Hostinger outage never drops
an inbound message. `media_path` stays null and the proxy endpoint serves as fallback.

### `services/whatsapp_webhook.py`
After the inbound message is committed, if `row.media_id` is set:
- Imports `get_credentials` and `cache_media` lazily (avoids circular imports).
- Calls `cache_media(db, row, wa_creds)` and commits again.
- Swallows any exception with a warning so a media failure never breaks the webhook.

### `services/whatsapp_conversations.py`
`to_message` now includes `"media_url": msg.media_path` so the frontend receives
the cached URL (or null when not yet cached).

### `routes/whatsapp_conversations.py`
- Added `from fastapi.responses import RedirectResponse` import.
- Added `from services.whatsapp_media import cache_media` import.
- New endpoint: `GET /{conversation_id}/messages/{message_id}/media`
  - Returns 404 when the message or its conversation is not found, or when it has no media.
  - Redirects to `media_path` if already cached.
  - Otherwise attempts to cache on demand and redirects on success.
  - Falls back to a Meta temporary CDN redirect when caching fails.
  - Returns 503 if none of the above produced a URL.

## Access / data impact

- `media_path` column already exists in `whatsapp_messages` (Phase 3 migration 006); no schema change.
- Hostinger vars must be set before media caching activates; without them `cache_media` logs a warning and exits.
- Media files land at `public_html/wa-media/` on the configured Hostinger website and are publicly accessible by URL.

## Verification

- `npx tsc --noEmit` on web → clean (0 errors, after adding `media_url: null` to the test fixture).
- Code logic reviewed manually.
- Not run against the live database in this session.
- Hostinger upload flow verified against the MCP connector's documented TUS protocol.

## Known issues / not done yet

- The proxy endpoint's schema detection (`db.get_bind().url.database`) may not resolve the
  current tenant's schema_name in all SQLAlchemy configurations; a more robust path is to
  pass `schema_name` through request state (future hardening).
- No automated tests for `cache_media` yet.
- Files on Hostinger are not cleaned up if a media message is deleted.
