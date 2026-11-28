"""
WhatsApp welcome message: the approved template a new lead receives.

WHAT IS A TEMPLATE MESSAGE?
  WhatsApp only lets a business send the first message to a customer as a template that Meta has
  approved. After the customer replies, free text is allowed for 24 hours.

WHERE THE SETTINGS COME FROM (per tenant, <schema>.whatsapp_config):
  phone number id, access token, api_version — the tenant's WhatsApp connection (Settings → WhatsApp)
  welcome_template    — template name. Empty = this tenant sends no welcome message.
  welcome_language    — template language code (default en_US)
  welcome_header_url  — image URL for a template with an image header (optional)
  Nothing is read from .env any more.

WHEN IT IS SENT:
  create_lead() in lead_service.py queues send_lead_welcome as a background task for a lead created
  by staff, the website form or Zapier/Google Sheets; the WhatsApp webhook calls it directly for a
  new WhatsApp lead. Excel import does not send one. The "WhatsApp" button on a lead sends it again
  through send_welcome().

WHY BEST-EFFORT?
  The welcome is a side effect. If Meta is down or the number is not on WhatsApp, the lead is still
  created. A failure is logged and staff can press the button to retry.
"""

import datetime
import logging

from sqlalchemy.orm import Session

from database import get_session_for_schema
from services.whatsapp_config_service import credentials_from, get_config
from services.whatsapp_meta import MetaApiError, send_template_message

logger = logging.getLogger(__name__)


class WelcomeNotSent(Exception):
    """The welcome cannot be sent for a reason staff can fix. The message says which."""


def _to_wa_number(phone: str) -> str:
    """
    Convert a phone number to the format WhatsApp expects: digits only, no +.

    Examples:
        "9000000003"      → "919000000003"  (adds India country code)
        "+91 9000000003"  → "919000000003"  (strips + and spaces)
        "919000000003"    → "919000000003"  (already correct)
    """
    digits = "".join(ch for ch in phone if ch.isdigit())
    # If the number is 10 digits, assume India (+91)
    if len(digits) == 10:
        digits = "91" + digits
    return digits


def send_welcome(db: Session, lead) -> str:
    """
    Send this tenant's welcome template to the lead and mark the lead as sent. Returns the wamid.

    Raises WelcomeNotSent when WhatsApp or the welcome template is not set up, or the lead has no
    phone, and MetaApiError when Meta refuses. The caller commits.
    """
    if not lead.phone:
        raise WelcomeNotSent("This lead has no phone number")
    cfg = get_config(db)
    if cfg is None:
        raise WelcomeNotSent("WhatsApp is not connected. Connect it in Settings → WhatsApp.")
    if not cfg.welcome_template:
        raise WelcomeNotSent("No welcome template is set in Settings → WhatsApp.")
    creds = credentials_from(cfg)  # CryptoError if the stored token cannot be decrypted

    # The welcome template may have an image header (no variables). Only slots with values at
    # send time need a component, so a static body needs none.
    components = []
    if cfg.welcome_header_url:
        components.append({
            "type": "header",
            "parameters": [{"type": "image", "image": {"link": cfg.welcome_header_url}}],
        })

    result = send_template_message(
        creds=creds,
        to=_to_wa_number(lead.phone),
        template_name=cfg.welcome_template,
        language=cfg.welcome_language or "en_US",
        components=components,
    )
    lead.whatsapp_sent = True
    lead.whatsapp_sent_at = datetime.datetime.now(datetime.timezone.utc)
    return result.message_id


def send_lead_welcome(lead_id: int, schema: str) -> None:
    """
    Background task: send the welcome to a new lead, once.

    Runs after the HTTP response, so it opens its own session for the tenant schema.
    Never raises: a failed welcome must not affect the lead.
    """
    try:
        with get_session_for_schema(schema) as db:
            from models.lead import Lead  # local import avoids a circular import

            lead = db.get(Lead, lead_id)
            if not lead:
                logger.warning("send_lead_welcome: lead %s not found in schema %s", lead_id, schema)
                return
            if not lead.phone or lead.whatsapp_sent:
                return
            cfg = get_config(db)
            if cfg is None or not cfg.welcome_template:
                return  # this tenant has not turned the welcome message on
            try:
                send_welcome(db, lead)
            except MetaApiError as exc:
                logger.warning(
                    "WhatsApp welcome failed for lead %s in %s: HTTP %s code %s — %s",
                    lead_id, schema, exc.http_status, exc.code, exc.message[:200],
                )
                return
            db.commit()
            logger.info("WhatsApp welcome sent to lead %s in %s", lead_id, schema)
    except Exception:
        # Catch-all: a background task failure must never crash the worker
        logger.exception("Unexpected error in send_lead_welcome for lead %s in %s", lead_id, schema)
