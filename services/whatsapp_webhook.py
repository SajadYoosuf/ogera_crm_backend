"""
What the WhatsApp webhook does with one verified change from Meta, inside one tenant schema.

The route (routes/webhooks.py) checks the signature, finds the tenant and hands each change here as a
background task. Ported from wacrm `api/whatsapp/webhook/route.ts` (processWebhook, processMessage,
handleReaction, handleStatusUpdate, parseMessageContent) and `lib/whatsapp/template-webhook.ts`
(MIT, © 2026 Arnas Donauskas). Where wacrm filters by account_id, this opens a session on the schema.

FOR EACH CHANGE
  - Template fields (status, quality, components): services/whatsapp_template_service.apply_webhook_change.
    It records what Meta says about a template; it never creates, submits or sends anything to Meta.
  - `value.statuses`: delivery receipts (services/whatsapp_status.py).
  - `value.messages`: customer messages, below.

A CUSTOMER MESSAGE
  1. A sender with no phone number (a WhatsApp username only) is skipped and logged (decision 9).
  2. A message id we already saved is ignored, so Meta's re-deliveries change nothing.
  3. The sender is found by phone as a lead and/or a contact.
     Lead: a "new" lead moves to "contacted" (logged on its timeline, no actor).
     Contact only: the message is saved to the contact's conversation; no lead is created (decision 5).
     Neither: a lead is created (source WhatsApp) and gets the tenant's welcome message, as before.
  4. The conversation for the number is found or created, the message saved (unread), the thread's
     last message, unread count and 24-hour window updated, and a closed thread reopened.
  5. Admins, managers and the lead's or contact's assignee get a notification.
  A reaction is not a message: it sets or clears the customer's emoji on the message it points to.
"""
import datetime
import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from database import get_session_for_schema
from models.contact import Contact
from models.lead import Lead
from models.whatsapp_message import WhatsAppMessage
from models.whatsapp_message_reaction import WhatsAppMessageReaction
from phone_utils import phone_key
import services.lead_service as lead_svc
from services.lead_access import head_employee_ids
from services.notification_service import create_notification
from services.record_log_service import add_log
from services.whatsapp_conversations import bump_inbound, get_or_create, preview, wa_number
from services.whatsapp_status import apply_status
from services.whatsapp_template_service import apply_webhook_change

logger = logging.getLogger(__name__)

TEMPLATE_FIELDS = {"message_template_status_update", "message_template_quality_update", "message_template_components_update"}
_STORED_TYPES = {"text", "image", "document", "audio", "video", "location", "template", "interactive"}
_MEDIA_TYPES = ("image", "video", "document", "audio", "sticker")
WHATSAPP_SOURCE_ID = 5  # lead_sources row for WhatsApp, as before


def handle_change(schema: str, waba_id: str, field: str, value: dict) -> None:
    """Background task: apply one webhook change. Never raises (a failed task must not crash the worker)."""
    try:
        if field in TEMPLATE_FIELDS:
            with get_session_for_schema(schema) as db:
                apply_webhook_change(db, field, value)  # commits itself
            return
        if value.get("statuses"):
            with get_session_for_schema(schema) as db:
                for status in value["statuses"]:
                    if isinstance(status, dict):
                        apply_status(db, status)
                db.commit()
        contacts = [c for c in value.get("contacts") or [] if isinstance(c, dict)]
        for i, message in enumerate(value.get("messages") or []):
            if not isinstance(message, dict):
                continue
            contact = contacts[i] if i < len(contacts) else (contacts[0] if contacts else {})
            profile = (contact.get("profile") or {}).get("name") if isinstance(contact.get("profile"), dict) else None
            process_inbound_message(schema, waba_id, message, profile)
    except Exception:
        logger.exception("WhatsApp webhook: error applying a %s change in %s", field or "messages", schema)


# ── Message content ──────────────────────────────────────────────────────────

def _received_at(message: dict) -> datetime.datetime:
    try:
        return datetime.datetime.fromtimestamp(int(message.get("timestamp")), tz=datetime.timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return datetime.datetime.now(datetime.timezone.utc)


def parse_content(message: dict) -> dict:
    """The text and media reference of a message, per type (wacrm parseMessageContent, without the media download)."""
    mtype = message.get("type") or ""
    out = {"text": None, "media_id": None, "media_mime": None, "media_filename": None}
    if mtype == "text":
        out["text"] = (message.get("text") or {}).get("body") or None
    elif mtype in _MEDIA_TYPES:
        media = message.get(mtype) or {}
        out["media_id"] = media.get("id")
        out["media_mime"] = media.get("mime_type")
        if mtype == "document":
            out["media_filename"] = media.get("filename")
            out["text"] = media.get("caption") or media.get("filename") or None
        elif mtype in ("image", "video"):
            out["text"] = media.get("caption") or None
    elif mtype == "location":
        loc = message.get("location") or {}
        parts = [loc.get("name"), loc.get("address")]
        if loc.get("latitude") is not None and loc.get("longitude") is not None:
            parts.append(f"{loc['latitude']},{loc['longitude']}")
        out["text"] = " - ".join(str(p) for p in parts if p) or None
    elif mtype == "interactive":
        inter = message.get("interactive") or {}
        reply = inter.get("button_reply") or inter.get("list_reply") or {}
        out["text"] = (reply.get("title") or reply.get("id")) if reply.get("id") else "[Interactive reply]"
    elif mtype == "button":
        button = message.get("button") or {}
        out["text"] = button.get("text") or button.get("payload") or None
    else:
        out["text"] = f"[Unsupported message type: {mtype}]"
    return out


def stored_type(mtype: str) -> str:
    if mtype in _STORED_TYPES:
        return mtype
    return {"sticker": "image", "button": "interactive"}.get(mtype, "text")


# ── One customer message ─────────────────────────────────────────────────────

def _is_stored(db, wamid: str | None) -> bool:
    if not wamid:
        return False
    return db.scalar(select(WhatsAppMessage.id).where(WhatsAppMessage.wamid == wamid).limit(1)) is not None


def _find_live(db, model, pk: str):
    return db.scalar(select(model).where(model.phone_key == pk, model.deleted_at.is_(None)).limit(1))


def _notify(db, lead: Lead | None, contact: Contact | None, phone: str, text: str | None) -> None:
    if lead is not None:
        name = f"{lead.first_name or ''} {lead.last_name or ''}".strip() or lead.phone or "Unknown"
        owner, entity, entity_id = lead.assigned_to, "lead", lead.id
    else:
        name = (contact.name if contact else None) or f"+{phone}"
        owner, entity, entity_id = (contact.assigned_to if contact else None), "contact", (contact.id if contact else None)
    message = (text or "Sent a media message")[:80]
    recipients = set(head_employee_ids(db))
    if owner:
        recipients.add(owner)
    for recipient_id in recipients:
        create_notification(db, recipient_id, "whatsapp_inbound", f"New WhatsApp from {name}", f"{name}: {message}", entity, entity_id)


def _apply_reaction(db, conv, message: dict) -> None:
    """The customer's emoji on one of the thread's messages; an empty emoji removes it (Meta's rule)."""
    reaction = message.get("reaction") or {}
    target_wamid = reaction.get("message_id")
    if not target_wamid:
        return
    target = db.scalar(select(WhatsAppMessage).where(
        WhatsAppMessage.wamid == target_wamid, WhatsAppMessage.conversation_id == conv.id))
    if target is None:
        logger.warning("WhatsApp reaction: message %s not found in this conversation; skipped", target_wamid)
        return
    row = db.scalar(select(WhatsAppMessageReaction).where(
        WhatsAppMessageReaction.message_id == target.id, WhatsAppMessageReaction.direction == "in"))
    emoji = (reaction.get("emoji") or "")[:16]
    if not emoji:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(WhatsAppMessageReaction(message_id=target.id, emoji=emoji, direction="in"))
    else:
        row.emoji = emoji


def process_inbound_message(schema: str, waba_id: str, message: dict, profile_name: str | None = None) -> None:
    """Save one customer message (see the module docstring). Never raises."""
    from services.whatsapp_service import send_lead_welcome

    phone = message.get("from") or ""
    wamid = message.get("id")
    mtype = message.get("type") or ""
    if not phone:
        logger.warning("WhatsApp webhook: message %s has no phone number (username-only sender); skipped", wamid)
        return
    pk = phone_key(phone) if len("".join(c for c in phone if c.isdigit())) >= 7 else None
    if not pk:
        return
    try:
        with get_session_for_schema(schema) as db:
            if mtype != "reaction" and _is_stored(db, wamid):
                return  # Meta re-delivered a message we already saved
            lead = _find_live(db, Lead, pk)
            contact = _find_live(db, Contact, pk)

            if mtype == "reaction":
                if lead is None and contact is None:
                    return  # nothing to react to from an unknown number
                conv, _ = get_or_create(db, wa_number(phone), lead_id=lead.id if lead else None,
                                        contact_id=contact.id if contact else None, profile_name=profile_name)
                db.flush()
                _apply_reaction(db, conv, message)
                db.commit()
                return

            content = parse_content(message)
            created_lead = False
            if lead is not None:
                if lead.status == "new":
                    lead.status = "contacted"
                    # No actor: the customer caused this change, not an employee
                    add_log(db, "lead", lead.id, "status_changed", None, "new", "contacted")
            elif contact is None:
                lead = lead_svc.create_lead(
                    db=db,
                    schema=schema,
                    first_name="WhatsApp",  # we don't have a name yet
                    last_name="Enquiry",
                    source_id=WHATSAPP_SOURCE_ID,
                    phone=phone,
                    raw_payload={
                        "source": "whatsapp_inbound", "waba_id": waba_id, "message_id": wamid,
                        "message_type": mtype, "message_text": content["text"], "timestamp": message.get("timestamp"),
                    },
                    notes=content["text"] or None,
                )
                created_lead = True

            conv, _ = get_or_create(db, wa_number(phone), lead_id=lead.id if lead else None,
                                    contact_id=contact.id if contact else None, profile_name=profile_name)
            db.flush()
            at = _received_at(message)
            ctype = stored_type(mtype)
            row = WhatsAppMessage(
                conversation_id=conv.id, lead_id=lead.id if lead else None, direction="in", wamid=wamid,
                content_type=ctype, body=content["text"], status="received", created_at=at,
                media_id=content["media_id"], media_mime=content["media_mime"], media_filename=content["media_filename"],
                reply_to_wamid=(message.get("context") or {}).get("id"),
            )
            try:
                with db.begin_nested():
                    db.add(row)
            except IntegrityError:
                db.rollback()
                return  # the same message arrived twice at the same moment
            bump_inbound(conv, preview(ctype, content["text"]), at)
            _notify(db, lead, contact, wa_number(phone), content["text"])
            db.commit()
            lead_id = lead.id if lead else None
            if row.media_id:
                try:
                    from services.whatsapp_config_service import get_credentials
                    from services.whatsapp_media import cache_media
                    wa_creds = get_credentials(db, schema)
                    cache_media(db, row, wa_creds)
                    db.commit()
                except Exception:
                    logger.warning("Media cache skipped for message %s", row.id, exc_info=True)
        if created_lead and lead_id:
            send_lead_welcome(lead_id, schema)  # opens its own session
    except Exception:
        logger.exception("Error processing WhatsApp message %s from %s in schema %s", wamid, phone, schema)
