# WhatsApp quick replies — backend

**Date:** 2026-11-29
**Branch:** feat/leads-mvp-backend
**Related web note:** `ogera_crm_web/docs/changes/2026-11-29-whatsapp-quick-replies.md`

## What changed

### `models/whatsapp_quick_reply.py` (new)
SQLAlchemy model for the `whatsapp_quick_replies` table (created by migration 006):
- `id`, `title VARCHAR(100)`, `shortcut VARCHAR(30) UNIQUE`, `body TEXT`, `created_by`, timestamps.

### `models/__init__.py`
Added `WhatsAppQuickReply` import and `__all__` entry.

### `routes/whatsapp_quick_replies.py` (new)
CRUD router at `GET/POST /whatsapp/quick-replies` and `PATCH/DELETE /whatsapp/quick-replies/{id}`:
- **GET** — all authenticated staff (uses `get_current_user`).
- **POST** — requires `whatsapp_settings c` permission; returns 409 on duplicate shortcut.
- **PATCH** — requires `whatsapp_settings u`; 409 on duplicate shortcut for another row.
- **DELETE** — requires `whatsapp_settings d`; returns 204.

Shortcut is validated by Pydantic regex `^[a-z0-9_-]+$`.

### `routes/__init__.py`
Added `whatsapp_quick_replies_router` import and `__all__` entry.

### `main.py`
Added `app.include_router(whatsapp_quick_replies_router, prefix=_V1)` after the templates router.

## Access / data impact

- Table `whatsapp_quick_replies` already created by migration 006 with four starter rows (`hi`, `price`, `location`, `thanks`).
- No schema change in this commit.
- All staff can list; only roles with `whatsapp_settings c/u/d` can mutate.

## Verification

- Code logic reviewed manually.
- Not run against the live database in this session.
- No automated test yet.

## Known issues / not done yet

- Pagination not implemented (table is expected to stay small).
- No search/filter parameter on the list endpoint.
