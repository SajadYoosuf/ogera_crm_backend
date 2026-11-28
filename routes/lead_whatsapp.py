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
from models.whatsapp_template import WhatsAppTemplate
import services.lead_service as lead_svc
from services.lead_access import ensure_can_work_lead
from services.whatsapp_config_service import get_credentials
from services.whatsapp_meta import MetaApiError, send_template_message, send_text_message
from services.whatsapp_service import _to_wa_number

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

        creds = get_credentials(db)  # 404 when this tenant has not connected WhatsApp
        to = _to_wa_number(lead.phone)

        try:
            if body.template_name:
                result = send_template_message(
                    creds=creds,
                    to=to,
                    template_name=body.template_name,
                    language=_template_language(db, body.template_name),
                    params=body.template_params,
                )
                content_type, content_body = "template", None
            else:
                result = send_text_message(creds=creds, to=to, text=body.message)
                content_type, content_body = "text", body.message
        except MetaApiError as exc:
            logger.warning("WhatsApp send failed for lead %s: HTTP %s code %s", lead_id, exc.http_status, exc.code)
            raise HTTPException(502, detail=f"WhatsApp did not send the message: {exc.message}")
        wamid = result.message_id

        msg = WhatsAppMessage(
            lead_id=lead_id,
            direction="out",
            wamid=wamid,
            content_type=content_type,
            body=content_body,
            template_name=body.template_name,
            sent_by=current_user.id,
            status="sent",
        )
        db.add(msg)
        db.commit()
        db.refresh(msg)
        return _to_dict(msg)
    except OperationalError as exc:
        logger.error("send_reply — DB error: %s", exc)
        raise HTTPException(503, detail="Server unavailable, please retry in a moment.")


def _template_language(db, template_name: str) -> str:
    """The language of the tenant's saved template with this name (approved first), else en_US."""
    rows = db.execute(
        select(WhatsAppTemplate.language, WhatsAppTemplate.status).where(WhatsAppTemplate.name == template_name)
    ).all()
    if not rows:
        return "en_US"
    rows.sort(key=lambda r: r.status != "APPROVED")
    return rows[0].language or "en_US"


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
