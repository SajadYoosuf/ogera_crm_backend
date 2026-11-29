"""
Send a staff message (text or template) in a conversation and save it.

Used by the lead reply route (routes/lead_whatsapp.py) and the conversation reply route
(routes/whatsapp_conversations.py). Ported from wacrm `lib/whatsapp/send-message.ts` (MIT, © 2026 Arnas
Donauskas). Phase 4 adds: 24-hour window enforcement, reply quotes (reply_to_wamid).
"""
import datetime
import logging

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from models.whatsapp_conversation import WhatsAppConversation
from models.whatsapp_message import WhatsAppMessage
from models.whatsapp_template import WhatsAppTemplate
from services.whatsapp_config_service import get_credentials
from services.whatsapp_conversations import WINDOW, record_outbound
from services.whatsapp_meta import MetaApiError, send_template_message, send_text_message

logger = logging.getLogger(__name__)


def _window_open(conv: WhatsAppConversation) -> bool:
    """True when the customer wrote within the last 24 hours."""
    if not conv.last_inbound_at:
        return False
    last = conv.last_inbound_at
    if last.tzinfo is None:
        last = last.replace(tzinfo=datetime.timezone.utc)
    return datetime.datetime.now(datetime.timezone.utc) - last < WINDOW


def template_language(db: Session, template_name: str) -> str:
    """The language of the tenant's saved template with this name (approved first), else en_US."""
    rows = db.execute(
        select(WhatsAppTemplate.language, WhatsAppTemplate.status).where(WhatsAppTemplate.name == template_name)
    ).all()
    if not rows:
        return "en_US"
    rows.sort(key=lambda r: r.status != "APPROVED")
    return rows[0].language or "en_US"


def send_in_conversation(
    db: Session,
    conv: WhatsAppConversation,
    *,
    employee_id: int,
    message: str | None = None,
    template_name: str | None = None,
    template_params: list[str] | None = None,
    reply_to_wamid: str | None = None,
) -> WhatsAppMessage:
    """
    Send to the conversation's number and save the message. 400 without content or when the free-text
    window is closed, 404 when the tenant has not connected WhatsApp, 502 with Meta's reason when Meta
    refuses. The caller commits.
    """
    if not message and not template_name:
        raise HTTPException(400, detail="Provide either message or template_name")
    if message and not template_name and not _window_open(conv):
        raise HTTPException(
            400,
            detail="The 24-hour reply window for this conversation is closed. "
                   "Switch to a template to reach this customer.",
        )
    creds = get_credentials(db)  # 404 when this tenant has not connected WhatsApp
    try:
        if template_name:
            result = send_template_message(
                creds=creds, to=conv.wa_phone, template_name=template_name,
                language=template_language(db, template_name), params=template_params or [],
                context_message_id=reply_to_wamid,
            )
        else:
            result = send_text_message(
                creds=creds, to=conv.wa_phone, text=message,
                context_message_id=reply_to_wamid,
            )
    except MetaApiError as exc:
        logger.warning("WhatsApp send failed in conversation %s: HTTP %s code %s", conv.id, exc.http_status, exc.code)
        raise HTTPException(502, detail=f"WhatsApp did not send the message: {exc.message}")
    return record_outbound(
        db, conv, wamid=result.message_id,
        content_type="template" if template_name else "text",
        body=None if template_name else message,
        sent_by=employee_id, template_name=template_name,
        template_params=list(template_params) if template_name and template_params else None,
        reply_to_wamid=reply_to_wamid,
    )
