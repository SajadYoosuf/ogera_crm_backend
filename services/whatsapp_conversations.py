"""
WhatsApp conversations: one thread per WhatsApp number, linked to a lead and/or a contact.

Ported in spirit from wacrm `findOrCreateConversation` (webhook route), `lib/conversations/reopen.ts` and the
`bump_conversation_on_inbound` RPC (MIT, © 2026 Arnas Donauskas). wacrm finds a conversation by contact inside
an account_id; here the tenant is the schema and the key is the number (`wa_phone`).

WHO SEES A CONVERSATION (decision 5 of Phase 3)
  Admins and managers (heads): every conversation, including numbers linked to neither lead nor contact.
  Other staff: conversations whose lead is assigned to them, or whose contact is assigned to them or was
  created by them (the same rule as the leads and contacts lists). Opening one conversation also allows a
  lead they have an open follow-up on, as the lead screens do.
The conversation's own `assigned_to` is not used: the owner is the lead's or contact's assignee.
"""
import datetime

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.contact import Contact
from models.employee import Employee
from models.lead import Lead
from models.whatsapp_conversation import WhatsAppConversation
from models.whatsapp_message import WhatsAppMessage
from models.whatsapp_message_reaction import WhatsAppMessageReaction
from services.lead_access import can_view_lead, can_work_contact, is_head
from services.whatsapp_status import apply_pending

WINDOW = datetime.timedelta(hours=24)


def now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _aware(value: datetime.datetime | None) -> datetime.datetime | None:
    """SQLite gives naive datetimes back; treat them as UTC so comparisons work in tests and on PostgreSQL."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=datetime.timezone.utc)
    return value


def wa_number(phone: str) -> str:
    """Digits only, with India's 91 added to a 10-digit number (same rule as the welcome send)."""
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    return "91" + digits if len(digits) == 10 else digits


# ── Find or create ───────────────────────────────────────────────────────────

def get_or_create(
    db: Session,
    wa_phone: str,
    *,
    lead_id: int | None = None,
    contact_id: int | None = None,
    profile_name: str | None = None,
) -> tuple[WhatsAppConversation, bool]:
    """
    The conversation for this number, created if needed, and whether it was created.
    A thread saved under another spelling of the number (found through its lead or contact) is reused and its
    number corrected. The lead and contact links are filled in when missing, never replaced. The caller commits.
    """
    conv = db.scalar(select(WhatsAppConversation).where(WhatsAppConversation.wa_phone == wa_phone))
    if conv is None and (lead_id or contact_id):
        by_link = WhatsAppConversation.lead_id == lead_id if lead_id else WhatsAppConversation.contact_id == contact_id
        conv = db.scalar(select(WhatsAppConversation).where(by_link).order_by(WhatsAppConversation.id).limit(1))
        if conv is not None:
            conv.wa_phone = wa_phone
    created = False
    if conv is None:
        conv = WhatsAppConversation(wa_phone=wa_phone, status="open", unread_count=0)
        try:
            with db.begin_nested():
                db.add(conv)
        except IntegrityError:  # another delivery created it at the same moment
            conv = db.scalar(select(WhatsAppConversation).where(WhatsAppConversation.wa_phone == wa_phone))
        else:
            created = True
    if lead_id:
        if not conv.lead_id:
            conv.lead_id = lead_id
        elif conv.lead_id != lead_id:
            # The conversation may still point at a soft-deleted lead.  Replace the
            # stale link so the inbox shows the current live lead going forward.
            stale = db.scalar(select(Lead).where(Lead.id == conv.lead_id).limit(1))
            if stale is None or stale.deleted_at is not None:
                conv.lead_id = lead_id
    if contact_id and not conv.contact_id:
        conv.contact_id = contact_id
    if profile_name:
        conv.profile_name = profile_name[:150]
    return conv, created


def get_or_404(db: Session, conversation_id: int) -> WhatsAppConversation:
    conv = db.get(WhatsAppConversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conv


# ── Who may see it ───────────────────────────────────────────────────────────

def _live(row) -> bool:
    return row is not None and getattr(row, "deleted_at", None) is None


def can_view(db: Session, employee: Employee, conv: WhatsAppConversation) -> bool:
    if is_head(employee):
        return True
    lead = db.get(Lead, conv.lead_id) if conv.lead_id else None
    if _live(lead) and can_view_lead(employee, lead):
        return True
    contact = db.get(Contact, conv.contact_id) if conv.contact_id else None
    return _live(contact) and can_work_contact(employee, contact)


def ensure_can_view(db: Session, employee: Employee, conv: WhatsAppConversation) -> None:
    if not can_view(db, employee, conv):
        raise HTTPException(status_code=403, detail="Only the assigned employee or an admin or manager can open this conversation")


def visible_filter(employee: Employee):
    """WHERE clause for the list; the query must outer-join Lead and Contact on the conversation's links."""
    if is_head(employee):
        return None
    return or_(
        (Lead.assigned_to == employee.id) & Lead.deleted_at.is_(None),
        ((Contact.assigned_to == employee.id) | (Contact.created_by == employee.id)) & Contact.deleted_at.is_(None),
    )


# ── Updates when a message is saved ──────────────────────────────────────────

def preview(content_type: str, body: str | None, template_name: str | None = None) -> str:
    """One line for the conversation list."""
    if body:
        return body[:500]
    if content_type == "template":
        return f"Template: {template_name}" if template_name else "Template message"
    return {"image": "Photo", "video": "Video", "audio": "Voice message", "document": "Document",
            "location": "Location", "sticker": "Sticker"}.get(content_type, f"[{content_type}]")


def bump_inbound(conv: WhatsAppConversation, text: str, at: datetime.datetime) -> None:
    """A customer message: newest text, unread +1, the 24-hour window restarts, a closed thread reopens."""
    conv.last_message_text = text
    if conv.last_message_at is None or _aware(conv.last_message_at) <= at:
        conv.last_message_at = at
    if conv.last_inbound_at is None or _aware(conv.last_inbound_at) <= at:
        conv.last_inbound_at = at
    conv.unread_count = (conv.unread_count or 0) + 1
    if conv.status == "closed":
        conv.status = "open"
    conv.updated_at = now()


def record_outbound(
    db: Session,
    conv: WhatsAppConversation,
    *,
    wamid: str,
    content_type: str,
    body: str | None,
    sent_by: int | None,
    lead_id: int | None = None,
    template_name: str | None = None,
    template_params: list | None = None,
    reply_to_wamid: str | None = None,
) -> WhatsAppMessage:
    """Save a message Meta accepted, apply any receipt that arrived first, and update the thread. The caller commits."""
    at = now()
    msg = WhatsAppMessage(
        conversation_id=conv.id, lead_id=lead_id or conv.lead_id, direction="out", wamid=wamid,
        content_type=content_type, body=body, template_name=template_name,
        template_params=template_params or None, sent_by=sent_by, status="sent", sent_at=at,
        reply_to_wamid=reply_to_wamid,
    )
    db.add(msg)
    db.flush()
    apply_pending(db, msg)
    conv.last_message_text = preview(content_type, body, template_name)
    conv.last_message_at = at
    conv.updated_at = at
    return msg


# ── What the API returns ─────────────────────────────────────────────────────

def window_expires_at(conv: WhatsAppConversation) -> datetime.datetime | None:
    last = _aware(conv.last_inbound_at)
    return last + WINDOW if last else None


def to_summary(conv: WhatsAppConversation, lead: Lead | None, contact: Contact | None, owner_names: dict) -> dict:
    owner_id = (lead.assigned_to if lead else None) or (contact.assigned_to if contact else None)
    lead_name = f"{lead.first_name or ''} {lead.last_name or ''}".strip() if lead else ""
    name = lead_name or (contact.name if contact else None) or conv.profile_name or f"+{conv.wa_phone}"
    expires = window_expires_at(conv)
    return {
        "id": conv.id,
        "wa_phone": conv.wa_phone,
        "name": name,
        "profile_name": conv.profile_name,
        "lead_id": conv.lead_id,
        "contact_id": conv.contact_id,
        "lead_status": lead.status if lead else None,
        "status": conv.status,
        "unread_count": conv.unread_count or 0,
        "last_message_text": conv.last_message_text,
        "last_message_at": conv.last_message_at,
        "last_inbound_at": conv.last_inbound_at,
        "window_open": bool(expires and expires > now()),
        "window_expires_at": expires,
        "owner_id": owner_id,
        "owner_name": owner_names.get(owner_id),
        "updated_at": conv.updated_at,
    }


def to_message(msg: WhatsAppMessage, reactions: list[WhatsAppMessageReaction], reply_to: WhatsAppMessage | None) -> dict:
    return {
        "id": msg.id,
        "conversation_id": msg.conversation_id,
        "lead_id": msg.lead_id,
        "direction": msg.direction,
        "wamid": msg.wamid,
        "content_type": msg.content_type,
        "body": msg.body,
        "template_name": msg.template_name,
        "media_mime": msg.media_mime,
        "media_filename": msg.media_filename,
        "has_media": bool(msg.media_id),
        "media_url": msg.media_path,
        "sent_by": msg.sent_by,
        "status": msg.status,
        "is_read": msg.direction != "in" or msg.status == "read",
        "error_code": msg.error_code,
        "error_message": msg.error_message,
        "created_at": msg.created_at,
        "sent_at": msg.sent_at,
        "delivered_at": msg.delivered_at,
        "read_at": msg.read_at,
        "reply_to": None if reply_to is None else {
            "id": reply_to.id, "direction": reply_to.direction,
            "text": preview(reply_to.content_type, reply_to.body, reply_to.template_name),
        },
        "reactions": [{"emoji": r.emoji, "direction": r.direction, "employee_id": r.employee_id} for r in reactions],
    }
