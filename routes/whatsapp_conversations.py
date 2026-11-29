"""
WhatsApp conversations router: the inbox by conversation (one thread per WhatsApp number).

  GET    /whatsapp/conversations                     — list (status, search, updated_since for polling)
  GET    /whatsapp/conversations/unread-count         — conversations with unread messages (sidebar badge)
  GET    /whatsapp/conversations/{id}                 — one conversation
  GET    /whatsapp/conversations/{id}/messages        — its messages, oldest first (before_id for older pages)
  POST   /whatsapp/conversations/{id}/messages        — send a text or template reply
  POST   /whatsapp/conversations/{id}/read            — mark it read
  PATCH  /whatsapp/conversations/{id}                 — set status: open | pending | closed
  POST   /whatsapp/conversations/{id}/assign          — admin/manager: give its lead to an employee

ACCESS (services/whatsapp_conversations.py): admins and managers see every conversation; other staff see the
ones whose lead or contact is theirs. Numbers linked to neither are for admins and managers only.

The older lead-keyed routes (/whatsapp-inbox/*, /leads/{id}/whatsapp-*) stay until the web inbox moves here.
"""
import datetime
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from auth import get_current_user, get_tenant_db
from models.contact import Contact
from models.employee import Employee
from models.lead import Lead
from models.whatsapp_conversation import WhatsAppConversation
from models.whatsapp_message import WhatsAppMessage
from models.whatsapp_message_reaction import WhatsAppMessageReaction
import services.lead_service as lead_svc
from services.lead_access import ensure_is_head
from services import whatsapp_conversations as conv_svc
from services.whatsapp_config_service import get_credentials
from services.whatsapp_meta import MetaApiError, send_reaction_message
from services.whatsapp_send import send_in_conversation
from services.whatsapp_config_service import get_credentials as get_wa_creds
from services.whatsapp_media import cache_media

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/whatsapp/conversations", tags=["whatsapp-conversations"])


class StatusBody(BaseModel):
    status: Literal["open", "pending", "closed"]


class AssignBody(BaseModel):
    employee_id: int


class ReplyBody(BaseModel):
    message: str | None = Field(None, max_length=4096)
    template_name: str | None = Field(None, max_length=512)
    template_params: list[str] = []
    reply_to_wamid: str | None = Field(None, max_length=512)


class ReactBody(BaseModel):
    emoji: str = Field("", max_length=16)


def _base_query():
    return (
        select(WhatsAppConversation, Lead, Contact)
        .outerjoin(Lead, Lead.id == WhatsAppConversation.lead_id)
        .outerjoin(Contact, Contact.id == WhatsAppConversation.contact_id)
    )


def _visible(query, user: Employee):
    rule = conv_svc.visible_filter(user)
    return query if rule is None else query.where(rule)


def _owner_names(db: Session, rows) -> dict:
    ids = {(lead.assigned_to if lead else None) or (contact.assigned_to if contact else None) for _, lead, contact in rows}
    ids.discard(None)
    if not ids:
        return {}
    return {e.id: e.name for e in db.scalars(select(Employee).where(Employee.id.in_(ids))).all()}


def _one(db: Session, user: Employee, conversation_id: int) -> WhatsAppConversation:
    conv = conv_svc.get_or_404(db, conversation_id)
    conv_svc.ensure_can_view(db, user, conv)
    return conv


def _summary(db: Session, conv: WhatsAppConversation) -> dict:
    lead = db.get(Lead, conv.lead_id) if conv.lead_id else None
    contact = db.get(Contact, conv.contact_id) if conv.contact_id else None
    rows = [(conv, lead, contact)]
    return conv_svc.to_summary(conv, lead, contact, _owner_names(db, rows))


@router.get("", summary="List WhatsApp conversations")
def list_conversations(
    status: Literal["open", "pending", "closed"] | None = Query(None, description="Only this status; all when left out"),
    search: str | None = Query(None, max_length=100),
    updated_since: datetime.datetime | None = Query(None, description="Only conversations changed after this time"),
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    q = _visible(_base_query(), current_user)
    if status:
        q = q.where(WhatsAppConversation.status == status)
    if search and search.strip():
        term = f"%{search.strip()}%"
        q = q.where(or_(
            Lead.first_name.ilike(term), Lead.last_name.ilike(term), Lead.phone.ilike(term),
            Contact.name.ilike(term), WhatsAppConversation.wa_phone.ilike(term), WhatsAppConversation.profile_name.ilike(term),
        ))
    if updated_since is not None:
        q = q.where(WhatsAppConversation.updated_at > updated_since)
    total = db.scalar(select(func.count()).select_from(q.with_only_columns(WhatsAppConversation.id).subquery())) or 0
    rows = db.execute(
        q.order_by(
            WhatsAppConversation.last_message_at.is_(None),
            WhatsAppConversation.last_message_at.desc(),
            WhatsAppConversation.id.desc(),
        ).offset((page - 1) * page_size).limit(page_size)
    ).all()
    names = _owner_names(db, rows)
    return {
        "items": [conv_svc.to_summary(conv, lead, contact, names) for conv, lead, contact in rows],
        "total": total, "page": page, "page_size": page_size,
        "server_time": conv_svc.now(),  # pass back as updated_since on the next poll
    }


@router.get("/unread-count", summary="Conversations with unread messages")
def unread_count(db: Session = Depends(get_tenant_db), current_user: Employee = Depends(get_current_user)):
    q = _visible(_base_query(), current_user).where(WhatsAppConversation.unread_count > 0)
    count = db.scalar(select(func.count()).select_from(q.with_only_columns(WhatsAppConversation.id).subquery())) or 0
    return {"count": int(count)}


@router.get("/{conversation_id}", summary="Get one conversation")
def get_conversation(conversation_id: int, db: Session = Depends(get_tenant_db), current_user: Employee = Depends(get_current_user)):
    return _summary(db, _one(db, current_user, conversation_id))


@router.get("/{conversation_id}/messages", summary="Messages of a conversation, oldest first")
def list_messages(
    conversation_id: int,
    before_id: int | None = Query(None, description="Only messages older than this id (for loading earlier ones)"),
    limit: int = Query(100, ge=1, le=200),
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    conv = _one(db, current_user, conversation_id)
    q = select(WhatsAppMessage).where(WhatsAppMessage.conversation_id == conv.id)
    if before_id is not None:
        q = q.where(WhatsAppMessage.id < before_id)
    rows = list(reversed(db.scalars(q.order_by(WhatsAppMessage.id.desc()).limit(limit)).all()))
    ids = [m.id for m in rows]
    reactions: dict[int, list] = {}
    if ids:
        for r in db.scalars(select(WhatsAppMessageReaction).where(WhatsAppMessageReaction.message_id.in_(ids))).all():
            reactions.setdefault(r.message_id, []).append(r)
    quoted_wamids = {m.reply_to_wamid for m in rows if m.reply_to_wamid}
    quoted = {}
    if quoted_wamids:
        quoted = {m.wamid: m for m in db.scalars(select(WhatsAppMessage).where(
            WhatsAppMessage.conversation_id == conv.id, WhatsAppMessage.wamid.in_(quoted_wamids))).all()}
    return {
        "items": [conv_svc.to_message(m, reactions.get(m.id, []), quoted.get(m.reply_to_wamid)) for m in rows],
        "has_more": len(rows) == limit,
    }


@router.post("/{conversation_id}/messages", status_code=201, summary="Send a reply in a conversation")
def send_message(
    conversation_id: int,
    body: ReplyBody,
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    conv = _one(db, current_user, conversation_id)
    msg = send_in_conversation(
        db, conv, employee_id=current_user.id, message=body.message,
        template_name=body.template_name, template_params=body.template_params,
        reply_to_wamid=body.reply_to_wamid,
    )
    db.commit()
    db.refresh(msg)
    return conv_svc.to_message(msg, [], None)


@router.post("/{conversation_id}/read", summary="Mark a conversation read")
def mark_read(conversation_id: int, db: Session = Depends(get_tenant_db), current_user: Employee = Depends(get_current_user)):
    conv = _one(db, current_user, conversation_id)
    db.execute(
        update(WhatsAppMessage)
        .where(WhatsAppMessage.conversation_id == conv.id, WhatsAppMessage.direction == "in", WhatsAppMessage.status != "read")
        .values(status="read")
    )
    conv.unread_count = 0
    conv.updated_at = conv_svc.now()
    db.commit()
    return {"ok": True}


@router.patch("/{conversation_id}", summary="Set a conversation's status")
def set_status(
    conversation_id: int,
    body: StatusBody,
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    conv = _one(db, current_user, conversation_id)
    conv.status = body.status
    conv.updated_at = conv_svc.now()
    db.commit()
    return _summary(db, conv)


@router.post("/{conversation_id}/assign", summary="Give a conversation's lead to an employee (admin/manager)")
def assign(
    conversation_id: int,
    body: AssignBody,
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    ensure_is_head(current_user, "assign conversations")
    conv = conv_svc.get_or_404(db, conversation_id)
    if not conv.lead_id:
        if conv.contact_id:
            raise HTTPException(400, detail="This number belongs to a contact. Reassign it from the contact's page.")
        raise HTTPException(400, detail="This number is not linked to a lead or contact yet")
    assignee = db.get(Employee, body.employee_id)
    if not assignee or assignee.deleted_at is not None or not assignee.is_active:
        raise HTTPException(400, detail="That employee is not available for assignment")
    lead = lead_svc.get_lead(db, conv.lead_id)
    previous = lead.assigned_to
    updated = lead_svc.update_lead(db, lead.id, actor_id=current_user.id, assigned_to=body.employee_id)
    if updated.assigned_to != previous:
        lead_svc.notify_lead_assigned(db, updated, current_user.id)
    conv.updated_at = conv_svc.now()
    db.commit()
    return _summary(db, conv)


@router.post("/{conversation_id}/messages/{wamid}/react", summary="Set or clear the agent's emoji on a message")
def react_to_message(
    conversation_id: int,
    wamid: str,
    body: ReactBody,
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    conv = _one(db, current_user, conversation_id)
    target = db.scalar(
        select(WhatsAppMessage).where(
            WhatsAppMessage.wamid == wamid,
            WhatsAppMessage.conversation_id == conv.id,
        )
    )
    if target is None:
        raise HTTPException(404, detail="Message not found in this conversation")
    emoji = body.emoji.strip()[:16]
    creds = get_credentials(db)
    try:
        send_reaction_message(creds=creds, to=conv.wa_phone, message_id=wamid, emoji=emoji)
    except MetaApiError as exc:
        logger.warning("WhatsApp reaction failed in conversation %s: HTTP %s code %s", conv.id, exc.http_status, exc.code)
        raise HTTPException(502, detail=f"WhatsApp did not send the reaction: {exc.message}")
    row = db.scalar(
        select(WhatsAppMessageReaction).where(
            WhatsAppMessageReaction.message_id == target.id,
            WhatsAppMessageReaction.direction == "out",
        )
    )
    if not emoji:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(WhatsAppMessageReaction(
            message_id=target.id, emoji=emoji, direction="out", employee_id=current_user.id,
        ))
    else:
        row.emoji = emoji
        row.employee_id = current_user.id
    db.commit()
    return {"ok": True}


@router.get("/{conversation_id}/messages/{message_id}/media")
def get_message_media(
    conversation_id: int,
    message_id: int,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    """
    Fallback media proxy for messages whose media_path is not yet cached.
    If media_path is set, redirects there. Otherwise re-fetches from Meta
    and returns a redirect to Meta's temporary CDN URL.
    """
    conv = db.get(WhatsAppConversation, conversation_id)
    if not conv:
        raise HTTPException(404, detail="Conversation not found.")
    msg = db.scalar(
        select(WhatsAppMessage).where(
            WhatsAppMessage.id == message_id,
            WhatsAppMessage.conversation_id == conversation_id,
        )
    )
    if not msg:
        raise HTTPException(404, detail="Message not found.")
    if not msg.media_id:
        raise HTTPException(404, detail="This message has no media.")

    if msg.media_path:
        return RedirectResponse(url=msg.media_path)

    # Try to cache now and serve the result.
    try:
        schema = getattr(db.get_bind(), "url", None)
        schema_name = getattr(schema, "database", None) or ""
        wa_creds = get_wa_creds(db, schema_name)
        cache_media(db, msg, wa_creds)
        db.commit()
    except Exception:
        pass

    if msg.media_path:
        return RedirectResponse(url=msg.media_path)

    # Last resort: redirect to Meta's temporary CDN URL.
    import httpx as _httpx
    try:
        creds = get_wa_creds(db, getattr(db.get_bind(), "url", None) and db.get_bind().url.database or "")
        r = _httpx.get(
            f"{creds.base_url}/{msg.media_id}",
            headers={"Authorization": f"Bearer {creds.access_token}"},
            timeout=10.0,
        )
        cdn_url = r.json().get("url") if r.status_code == 200 else None
    except Exception:
        cdn_url = None

    if not cdn_url:
        raise HTTPException(503, detail="Media is not available yet. Try again in a moment.")
    return RedirectResponse(url=cdn_url)
