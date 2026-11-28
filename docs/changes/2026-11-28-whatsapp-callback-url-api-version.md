# WhatsApp: correct Callback URL in Settings, Graph API v25.0 by default

Date: 2026-11-28. Branch: `feat/leads-mvp-backend`. Follows
`2026-11-28-whatsapp-phase1-tenant-credentials.md`. Backend only.

## What changed

- **Callback URL** (`routes/whatsapp_config.py` `_webhook_url`): Settings → WhatsApp showed
  `<host>/webhooks/whatsapp`, but since `33ecda0` (all routes under `/api/v1`) the webhook lives at
  `<host>/api/v1/webhooks/whatsapp`. A client copying the shown URL into Meta got a URL that fails Meta's
  verification. The path is now taken from the app's own routing (`url_path_for`), so it always carries the
  prefix. `PUBLIC_API_URL` may be set with or without a trailing `/api/v1`; the prefix appears once.
- **Graph API version**: the default for a new connection is now `v25.0` (Meta supports it until
  29 July 2028), set in one place, `config.meta_api_version()` (`META_API_VERSION` overrides it). The model
  default, the save schema and the response schema all use it. Before, `v21.0` was hard-coded in three
  places; Meta ends `v21.0` on **21 January 2027**. The welcome and reply sends before Phase 1 used `v18.0`,
  which Meta ended on 26 January 2026; those calls kept working only because Meta upgrades calls to an
  ended version automatically.
- Checked before changing: Meta's WhatsApp changelog and the Graph v25.0 notes list nothing that affects
  the calls we make (send message, phone number and WABA reads, `subscribed_apps`, message templates). The
  v24.0 changes are a new messaging-limit field, error `131059` for a stale template paging cursor, and no
  `conversation` object in status webhooks (not read yet; relevant to Phase 3 receipts).

## Access / data impact

- No schema change. A saved connection keeps its own `api_version`. Ventino's row is `v21.0`; move it
  before 21 January 2027:

  ```sql
  UPDATE ventino.whatsapp_config SET api_version = 'v25.0';
  ```

  Then press Test connection in Settings to confirm.
- **Check the webhook in Meta:** if ventino's Meta app has the Callback URL without `/api/v1`, incoming
  WhatsApp messages have been failing since `33ecda0` was deployed. In the Meta App Dashboard → WhatsApp →
  Configuration, the URL must end in `/api/v1/webhooks/whatsapp`. Not checked from here.
- Set `PUBLIC_API_URL` on the server to the API's public address (for example `https://api.example.com`).
  Without it the URL is built from the incoming request, which behind a proxy can show `http://`.

## Verification

- `tests/test_whatsapp_config.py`: the URL shown for an unconfigured tenant is
  `http://testserver/api/v1/webhooks/whatsapp`; with `PUBLIC_API_URL` given as `https://api.example.com`,
  with a trailing `/`, or with `/api/v1`, it is `https://api.example.com/api/v1/webhooks/whatsapp`; a new
  connection saved without a version gets `v25.0`.
- All WhatsApp tests (config, templates, inbox, tenant credentials, isolation): 109 passed.
- Full suite on SQLite: 164 failed, 424 passed, 2 xfailed in 188.54s (0:03:08). The one failure that is new since the Phase 1 run (`test_partner_types.py::test_partner_types_list_matches_settings_and_is_open_to_staff`) also fails on a clean copy of `d1291de` plus this diff; it moves with the uncommitted `tests/seed_data.py` edits, not this change.
- Not done: no call to Meta, nothing run on the live database, Meta's saved Callback URL not inspected.

## Known issues or not done yet

- The web form still says the app secret is optional, and its version hint reads "Use the form v21.0." (a
  format example only; the value shown comes from the backend). Change with the next web WhatsApp work.
