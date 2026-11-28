"""
Lead WhatsApp inbox router.

ENDPOINTS:
    GET  /leads/{lead_id}/whatsapp-messages          — list messages (newest first)
    POST /leads/{lead_id}/whatsapp-reply             — send a free-text or template reply

The whatsapp_messages table must exist (see models/whatsapp_message.py for the
CREATE TABLE statement).

Authentication: same JWT as all other lead routes. Staff can only access leads
assigned to them.

Messages go out with the tenant's own WhatsApp connection (<schema>.whatsapp_config), never .env.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from auth import get_current_user
from models.employee import Employee
from models.whatsapp_message import WhatsAppMessage
import services.lead_service as lead_svc
from services.lead_access import ensure_can_work_lead
from services.whatsapp_conversations import get_or_create, wa_number
from services.whatsapp_send import send_in_conversation

logger = logging.getLogger(__name__)

router = APIRouter(tags=["lead-whatsapp"])



class ReplyBody(BaseModel):
    message: str | None = None          # free-text (24-hour window only)
    template_name: str | None = None    # template name if sending outside 24h window
    template_params: list[str] = []     # positional params for template body variables


@router.get("/leads/{lead_id}/whatsapp-messages", summary="List WhatsApp messages for a lead")
def list_messages(
    lead_id: int,
    current_user: Employee = Depends(get_current_user),
):
    db = current_user._db
    try:
        lead = lead_svc.get_lead(db, lead_id)
        ensure_can_work_lead(current_user, lead)

        rows = db.scalars(
            select(WhatsAppMessage)
            .where(WhatsAppMessage.lead_id == lead_id)
            .order_by(WhatsAppMessage.created_at.asc())
        ).all()
        return [_to_dict(r) for r in rows]
    except OperationalError as exc:
        logger.error("list_messages — DB error: %s", exc)
        raise HTTPException(503, detail="Server unavailable, please retry in a moment.")


@router.post("/leads/{lead_id}/whatsapp-reply", status_code=201, summary="Send a WhatsApp reply")
def send_reply(
    lead_id: int,
    body: ReplyBody,
    current_user: Employee = Depends(get_current_user),
):
    if not body.message and not body.template_name:
        raise HTTPException(400, detail="Provide either message or template_name")

    db = current_user._db
    try:
        lead = lead_svc.get_lead(db, lead_id)
        ensure_can_work_lead(current_user, lead)

        if not lead.phone:
            raise HTTPException(400, detail="This lead has no phone number")

        # The lead's conversation (created on its first message), so the reply shows in the inbox thread
        conv, _ = get_or_create(db, wa_number(lead.phone), lead_id=lead.id)
        db.flush()
        msg = send_in_conversation(
            db, conv, employee_id=current_user.id, message=body.message,
            template_name=body.template_name, template_params=body.template_params,
        )
        db.commit()
        db.refresh(msg)
        return _to_dict(msg)
    except OperationalError as exc:
        logger.error("send_reply — DB error: %s", exc)
        raise HTTPException(503, detail="Server unavailable, please retry in a moment.")


def _to_dict(m: WhatsAppMessage) -> dict:
    return {
        "id": m.id,
        "lead_id": m.lead_id,
        "direction": m.direction,
        "wamid": m.wamid,
        "content_type": m.content_type,
        "body": m.body,
        "template_name": m.template_name,
        "sent_by": m.sent_by,
        "status": m.status,
        # The web thread marks a conversation read while any incoming message has is_read false.
        "is_read": m.direction != "in" or m.status == "read",
        "created_at": m.created_at,
    }
