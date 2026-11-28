# WhatsApp Phase 1: tenant credentials, env cleanup, webhook always signed

Date: 2026-11-28. Branch: `feat/leads-mvp-backend`. Plan: `../docs/whatsapp-migration-plan.md` (workspace), Phase 1.
Backend only; the web app needs no change for this phase, so there is no web note.

## What changed

**Sending uses the tenant's own connection.** Every Meta call now takes its phone number id, access token
and Graph version from `<schema>.whatsapp_config` (saved in Settings → WhatsApp). Nothing is read from
`WHATSAPP_ACCESS_TOKEN` / `WHATSAPP_PHONE_NUMBER_ID` any more.

- `services/whatsapp_meta.py` (new): the Graph client, ported from wacrm `src/lib/whatsapp/meta-api.ts`
  (MIT, © 2026 Arnas Donauskas). Phase 1 ports `MetaApiError` and its parser, the recipient rule (phone
  number in `to`, WhatsApp-username id in `recipient`), `send_text_message` and `send_template_message`.
  wacrm's `account_id` filter has no equivalent: the caller's session is already on the tenant schema.
- `services/whatsapp_config_service.py`: `credentials_from(cfg)` and `load_credentials(db)` (for background
  jobs, returns None instead of an HTTP error). `get_config` treats a schema whose `whatsapp_config` lacks the
  migration 006 columns as "not connected" instead of failing. The "not configured" message now says where
  to connect.
- `services/whatsapp_service.py`: the welcome message uses the tenant's `welcome_template`,
  `welcome_language` and `welcome_header_url`. **No welcome template saved = no welcome message.** This
  replaces the global `WHATSAPP_TEMPLATE_SENDING_ENABLED` switch. `send_whatsapp_template` (which sent a
  hard-coded `welcome_lead` template) is removed.
- `routes/leads.py` `POST /leads/{id}/send-whatsapp` (the "WhatsApp" button): sends the tenant's welcome
  template again. It used to return 200 `{"success": false}` when nothing was sent, which the web button
  showed as "Sent". Every failure is now an error with a plain reason: 400 (not connected, no welcome
  template, no phone), 502 (Meta refused, with Meta's text), 500 (stored token cannot be decrypted).
- `routes/lead_whatsapp.py` `POST /leads/{id}/whatsapp-reply`: tenant credentials; 404 with a "connect it in
  Settings" message when the tenant has not connected WhatsApp (was 503). The number is normalised with
  `_to_wa_number` like the welcome (a 10-digit number gets 91), where it used to only strip `+`. A template
  reply uses the language of the tenant's saved template with that name (approved first), else `en_US`.
- `models/whatsapp_config.py`: the six columns migration 006 (A1) added: `connection_mode`,
  `registered_at`, `subscribed_at`, `welcome_template`, `welcome_language`, `welcome_header_url`.

**Webhook (`routes/webhooks.py`), ported from wacrm `webhook/route.ts`, `webhook-signature.ts`, `webhook-body.ts`:**

- The signature is always checked. A missing or wrong signature, or no secret configured at all, gets
  **401** (was: skipped when the secret was empty, and 200 on a bad signature).
- Secret: the tenant's own app secret (`whatsapp_config.app_secret_enc`) when saved, else `META_APP_SECRET`.
  The tenant is found from the ids in the body first; until the signature passes, only the tenant map and
  that tenant's secret are read, and each id is looked up once per request.
- Tenant: by `value.metadata.phone_number_id` (as wacrm), then by WABA id. `WHATSAPP_DEFAULT_SCHEMA` is
  gone: an event for a number no tenant connected is dropped. The `public.tenants.whatsapp_account_id`
  fallback is removed: that column is not in the `Tenant` model, so it always failed into its `except`.
- Verify handshake (GET): accepts `META_WEBHOOK_VERIFY_TOKEN` **or** any connected tenant's saved verify
  token, compared in constant time. Before, only `.env` was accepted, so the token Settings shows did not
  work. 400 for missing parameters, 403 for a wrong token.
- Bodies over 4 MB get 413; a body that is not JSON gets 400 (after the signature check).
- Message handling below the router (`_process_whatsapp_lead` and the rest) is unchanged. Receipts and
  template status events are still not processed (Phase 3).

**Env names (`config.py`).** Platform settings are read on each call through `meta_app_id()`,
`meta_app_secret()`, `meta_webhook_verify_token()`, `meta_api_version()`. New names, with the old name read
as a fallback for one release:

| New | Old (fallback, remove next release) |
|---|---|
| `META_APP_ID` | `WHATSAPP_APP_ID` |
| `META_APP_SECRET` | `WHATSAPP_APP_SECRET` |
| `META_WEBHOOK_VERIFY_TOKEN` | `WHATSAPP_VERIFY_TOKEN` |
| `META_API_VERSION` (default `v21.0`, used for a new connection) | — |

No longer read at all: `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_DEFAULT_SCHEMA`,
`WHATSAPP_TEMPLATE_SENDING_ENABLED`, `WHATSAPP_WELCOME_TEMPLATE`, `WHATSAPP_TEMPLATE_LANGUAGE`,
`WHATSAPP_WELCOME_HEADER_IMAGE`. `WHATSAPP_ENCRYPTION_KEY` is unchanged.

## Access / data impact

- No schema change in this phase; it relies on migration 006, already applied to `ventino`.
- **Welcome messages stay off after deploy**, as they are today (`WHATSAPP_TEMPLATE_SENDING_ENABLED` was not
  set): ventino's `welcome_template` is empty. To turn them on, run this on live (values copied from the
  current `.env`):

  ```sql
  UPDATE ventino.whatsapp_config
     SET welcome_template   = 'welcome',
         welcome_language   = 'en_US',
         welcome_header_url = 'https://ttvrcghiltekjvpxeumf.supabase.co/storage/v1/object/public/chat-media/account-dfdf600d-6052-4db7-b859-8c1830fe977c/1793889488334-www-ogera-biz-images-logo_ventino_stainl.jpg';
  ```

  From then on **every new lead with a phone** gets the welcome: created by staff, by the website form, by
  Zapier/Google Sheets, or by a first WhatsApp message. Excel import does not send one.
- Ventino's saved app secret is the same value as `.env`, and its row is used for the signature, so live
  webhooks keep verifying after deploy.
- Deploy: add `META_APP_SECRET`, `META_WEBHOOK_VERIFY_TOKEN`, `META_APP_ID` (and optionally
  `META_API_VERSION`) to the server env with the current values. Keep the old names one release, then remove
  them and the fallbacks in `config.py`.

## Verification

- New `tests/test_whatsapp_tenant_credentials.py` (21 tests, Meta faked): welcome with the tenant's
  credentials, template, language and header; no template = nothing sent; the button's error reasons and a
  Meta refusal; reply credentials, number format and template language; Meta error parsing; username
  recipients; a schema without migration 006; webhook own secret, platform secret, old env name, missing or
  wrong signature, no secret at all, routing by phone number id, unknown numbers, 413/400; verify with the
  platform token, the tenant token, wrong token and missing parameters.
- Updated `tests/test_isolation.py` (no WhatsApp env values in sending modules; new names blank) and
  `tests/test_leads_mvp.py::test_whatsapp_reply_validation` (404 instead of 503).
- Full suite on SQLite: 421 passed, 163 failed, 2 xfailed. The same suite on a clean export of the previous
  commit (`e1c37f1`) fails the same 163 tests plus 6 more (4 in `test_staff_location.py`, which another
  uncommitted change deletes, and 2 that the uncommitted `tests/seed_data.py` change appears to fix).
  No test fails only with this change. Every WhatsApp, webhook and isolation test passes. The 163 are in
  contacts, leads, tasks, mobile and team access, untouched by this phase.
- **Not done:** no call to the real Meta API, no webhook from Meta, nothing run on the live database.

## Known issues or not done yet

- `nexus_demo` has not had migration 006. Reading its connection returns "not connected"; saving a connection
  there would fail until the migration is run.
- The web app shows a generic "server ran into a problem" for 502, so Meta's refusal text (for example
  "outside the 24-hour window") is not shown in the inbox yet. To fix with the composer (Phase 4).
- `POST /leads/{id}/send-whatsapp` does not check that the user may work the lead (staff can send to any
  lead id). Existing gap; fixed with access rules in Phase 2.
- The web's `sendLeadWhatsApp` expects `{ queued }` but the backend returns `{ success }`. Harmless (the
  button only checks for an error); align when the web side of WhatsApp is touched.
- Receipts, template status webhooks, reactions and contact-only numbers: Phase 3.
