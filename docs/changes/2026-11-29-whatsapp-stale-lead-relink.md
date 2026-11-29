# WhatsApp conversation: relink stale lead_id on soft-delete

**Date:** 2026-11-29

## What changed

**File:** `services/whatsapp_conversations.py` — `get_or_create`

Previously the function only filled a conversation's `lead_id` when it was
empty (`if lead_id and not conv.lead_id`). It never replaced an existing link.

After a lead is soft-deleted the conversation still held the old `lead_id`.
The next inbound message from the same number created a new live lead, but
`get_or_create` left the conversation pointing at the deleted one. The inbox's
right panel then received a 404 fetching that lead.

The fix: when a new `lead_id` is passed in and it differs from the conversation's
current link, the existing linked lead is loaded. If that lead is missing or
soft-deleted the stale link is replaced with the new live lead id. Live links
are never touched.

## Access / data impact

Conversations whose `lead_id` points at a deleted lead will have that field
updated the next time an inbound message arrives from the same number. No
existing live links are affected. No migration is needed.

## Verification

- Reviewed logic by hand; the query is a single `select(Lead).where(Lead.id == ...).limit(1)`.
- No automated tests run (backend test suite does not exist yet).
- The frontend fix (commit 4978257 in ogera_crm_web) handles the residual 404
  for conversations that have not yet received a new message.

## Known issues / not done

- The stale `lead_id` is only corrected when a new inbound message arrives.
  Existing stale rows are not backfilled. The frontend's "lead deleted" state
  covers these until the customer messages again.
- No test for this code path.
