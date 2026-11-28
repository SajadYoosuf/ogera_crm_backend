# WhatsApp Phase 3a: conversations, receipts, reactions, contact-only numbers

Date: 2026-11-29. Branch: `feat/leads-mvp-backend`. Plan: `../docs/whatsapp-migration-plan.md` (workspace),
Phase 3, backend part. The web inbox (3b) still uses the older lead-keyed routes, which keep working.

Ported from wacrm (MIT, © 2026 Arnas Donauskas): `api/whatsapp/webhook/route.ts` (processMessage,
handleReaction, handleStatusUpdate, parseMessageContent, findOrCreateConversation),
`lib/whatsapp/message-status.ts`, `message-status-sync.ts`, `lib/conversations/reopen.ts`,
`template-webhook.ts` (field list). Where wacrm filters by `account_id`, this code opens a session on the
tenant's schema.

## What changed

**Models** (tables already created by migration 006; columns match exactly):
- `models/whatsapp_message.py`: the 14 columns 006 added (conversation, template link, media id/type/name,
  reply reference, error code and text, sent/delivered/read times); `lead_id` is optional.
- New: `whatsapp_conversation.py`, `whatsapp_pending_status.py`, `whatsapp_message_reaction.py`, all
  registered in `models/__init__.py` (with `WhatsAppTemplate`).

**Webhook** (`routes/webhooks.py` → new `services/whatsapp_webhook.py`): the route still checks the signature
and finds the tenant, then hands every change to `handle_change` as a background task:
- **Customer messages:** one conversation per number (`wa_phone`), linked to the lead and/or contact with
  that phone. A **contact-only number is now saved** to its conversation (before, it was dropped); no lead is
  created for it. An unknown number still creates a lead and gets the welcome. A "new" lead still moves to
  "contacted". The thread's last message, unread count and 24-hour window are updated; a **closed
  conversation reopens**. Re-deliveries are ignored (also guarded by the unique `wamid` index).
  Each type gets readable text: captions, document names, location, button taps, interactive replies;
  unsupported types say so. Media id, type and file name are stored (download and display: Phase 5).
  The quoted message of a reply is kept (`reply_to_wamid`).
  Senders with a WhatsApp username and no phone are skipped with a log line.
- **Reactions:** the customer's emoji is set, changed or cleared on the message it points to; a reaction
  is not a message and does not count as unread.
- **Delivery receipts** (`services/whatsapp_status.py`): sent → delivered → read, never backwards;
  `failed` only from `sent`, with Meta's code and reason saved. A receipt that arrives before its message
  is parked and applied when the message is saved (furthest status kept; parked rows expire after 24 h).
- **Template status, quality and components webhooks** now call the existing
  `whatsapp_template_service.apply_webhook_change`. It records what Meta says; for a template made directly
  in Meta it adds a placeholder row. It never creates, submits or sends anything to Meta.
- A thread saved under a different spelling of the number (found through its lead or contact) is reused
  and its number corrected.

**Sending:**
- New `services/whatsapp_send.py`: one send function used by the lead reply route and the new
  conversation reply route. Every sent message is now linked to its conversation, gets `sent_at`, and picks up
  any parked receipt.
- The **welcome message is now saved** in the lead's conversation (before, it was sent but never stored), so
  it shows in the thread and its receipts apply.

**New API** (`routes/whatsapp_conversations.py`, prefix `/api/v1/whatsapp/conversations`):

| Method | Path | Purpose |
|---|---|---|
| GET | `` | List: `status`, `search`, `updated_since` (poll with the returned `server_time`), paging. Each row: name, number, lead/contact, status, unread count, last message, 24-hour window, owner |
| GET | `/unread-count` | Conversations with unread messages |
| GET | `/{id}` | One conversation |
| GET | `/{id}/messages` | Oldest first, `before_id` + `limit` for older pages; each with status, error, reactions, quoted message |
| POST | `/{id}/messages` | Text or template reply (works for contact-only numbers) |
| POST | `/{id}/read` | Mark read |
| PATCH | `/{id}` | Status: open, pending or closed |
| POST | `/{id}/assign` | Admin/manager: reassign the conversation's **lead**. Contact-only: 400 "reassign it from the contact's page" |

The old `/whatsapp-inbox/*` routes are unchanged, except that marking a lead read there also clears its
conversation's unread count.

## Access / data impact

- Who sees a conversation: admins and managers all of them; other staff those whose lead is assigned to them
  or whose contact is assigned to or created by them; numbers linked to neither, admins and managers only.
  Opening a single conversation also allows a lead with an open follow-up for that user, as the lead screens do.
  Conversation status can be changed by anyone who can see it.
- No schema change. Live data on ventino today: 2 conversations, 3 messages, nothing parked.
- Notifications for a contact-only message go to admins, managers and the contact's owner, pointing at the contact.

## Verification

- New `tests/test_whatsapp_conversations.py` (29 tests, Meta faked): contact-only save and notifications;
  one conversation per number; another spelling reused and corrected; closed reopens; text per message type
  (6 cases); username-only sender skipped; reply quote; reactions set/change/clear/unknown target; ladder
  rules; receipts never backwards; failure reason kept; early receipt parked then applied; template status
  webhook; welcome saved in the thread; visibility for head, staff, contact owner and unlinked numbers; list
  order, unread and owner; status filter and change; read and badge; message paging; `updated_since`;
  assign lead vs contact; replying to a contact-only number; sign-in required; and one end-to-end signed
  webhook through the route with no stubs.
- The existing webhook tests in `tests/test_whatsapp_inbox.py` now call the new service and pass unchanged in
  what they check; the signature tests record `handle_change` instead of the removed `_process_whatsapp_lead`.
- All WhatsApp and lead tests: 182 passed. Full suite on SQLite: 457 passed, 164 failed, 2 xfailed: the same 164
  failures as before Phase 3a (none new); the 29 extra passes are the new tests.
- Not done: no webhook from Meta and no send to Meta; nothing run on the live database.

## Known issues or not done yet

- 24-hour window enforcement, template picker, quick replies, staff reactions, reply-quote sending: Phase 4.
- Media download, storage and display: Phase 5 (only the Meta media id is stored now).
- The new tables are not yet in `scripts/new_tenant/init_tenant_schema.sql`; a new tenant needs migration 006.
- Reassigning a contact-only conversation is left to the contact page (its history has a known bug, see the
  test triage).
- Readable explanations for Meta error codes (wacrm `meta-error-explain.ts`): not ported yet; the raw reason is shown.
