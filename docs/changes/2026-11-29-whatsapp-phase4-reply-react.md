# WhatsApp inbox Phase 4: reply-to quotes, outbound reactions, 24-hour window enforcement

**Date:** 2026-11-29
**Branch:** feat/leads-mvp-backend
**Related web note:** `ogera_crm_web/docs/changes/2026-11-29-whatsapp-phase4-reply-react.md`

## What changed

### `services/whatsapp_send.py`

- Added `import datetime` and `WINDOW = datetime.timedelta(hours=24)`.
- Added `_window_open(conv)` helper: returns `True` when `conv.last_inbound_at` is within 24 hours of now (UTC-aware).
- `send_in_conversation` now raises `HTTPException(400, detail="The 24-hour reply window for this conversation is closed. Switch to a template to reach this customer.")` when `message` is non-empty, `template_name` is absent, and `_window_open` returns `False`.
- Added `reply_to_wamid: str | None = None` parameter. When set, passes `context_message_id=reply_to_wamid` to `send_text_message` / `send_template_message`, which already accept and forward it as `context.message_id` in the Meta API body.

### `services/whatsapp_meta.py`

- Added `send_reaction_message(*, creds, to, message_id, emoji) -> MetaSendResult`. Posts `{"type": "reaction", "reaction": {"message_id": ..., "emoji": ...}}` via `_post_message`.

### `routes/whatsapp_conversations.py`

- Extended `ReplyBody` with `reply_to_wamid: str | None = Field(None, max_length=512)`.
- Added `ReactBody(BaseModel)` with `emoji: str = Field("", max_length=16)`.
- Updated `send_message` to pass `reply_to_wamid=body.reply_to_wamid` to `send_in_conversation`.
- Added new endpoint: `POST /{conversation_id}/messages/{wamid}/react`.
  - Verifies the message exists in this conversation.
  - Strips and clamps the emoji to 16 chars.
  - Calls `send_reaction_message`.
  - Upserts a `WhatsAppMessageReaction` row with `direction="out"`, `employee_id=current_user.id`.
  - Returns `{"ok": True}`.

## Access / data impact

- The 24-hour window check is now enforced server-side. Any caller (including direct API calls) that tries to send free text to a closed window receives HTTP 400.
- Outbound reactions write to `whatsapp_message_reactions`. The table schema was introduced in Phase 3; no migration needed.
- No role restriction on reactions — any authenticated staff can react from their own conversation.

## Verification

- Code logic reviewed manually.
- Not run against the live database in this session.
- No automated test suite exists for the WhatsApp service yet.

## Known issues / not done yet

- Un-react (send empty emoji) has no dedicated UI; the route supports it (empty string emoji clears the reaction on Meta's side) but the frontend shows no button for it.
- If `last_inbound_at` is null for an outbound-only conversation, `_window_open` returns `False` and free text is blocked (correct — no 24-hour window has opened at all).
