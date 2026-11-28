"""
Webhooks router — receives inbound events from external services.

CURRENTLY HANDLES:
  WhatsApp Business API webhook — inbound messages from customers on WhatsApp.

HOW WHATSAPP WEBHOOKS WORK:
  1. Meta calls GET /webhooks/whatsapp with hub.mode, hub.verify_token, hub.challenge.
     We echo back hub.challenge to prove we control the endpoint.
  2. After verification, Meta sends POST /webhooks/whatsapp for every event, signed with
     HMAC-SHA256 of the raw body (X-Hub-Signature-256 header).
  3. We find the tenant schema, check the signature with that tenant's secret, and only then
     touch any data. A bad or missing signature is answered with 401.
  4. For each inbound message we find the sender as a lead or contact in that schema.
     New: create a lead (source="whatsapp") and send the tenant's welcome template.
     Existing lead: a "new" lead moves to "contacted".
     The message is saved (unread) and admins, managers and the assignee are notified.
     A message id we already saved is ignored.
  5. Valid requests get HTTP 200 straight away; the work runs as a background task.

Ported from wacrm `api/whatsapp/webhook/route.ts`, `lib/whatsapp/webhook-signature.ts` and
`lib/whatsapp/webhook-body.ts` (MIT, © 2026 Arnas Donauskas). wacrm keeps every tenant in one set
of tables with an account_id column; here each tenant is a schema, so where wacrm filters by
account_id we open a session for the tenant's schema instead.

WHICH TENANT (public.whatsapp_tenant_map, written when a tenant saves Settings → WhatsApp):
  Messages and receipts: by value.metadata.phone_number_id, as wacrm does. Events without a phone
  number id (template status) and an unknown phone number id fall back to the WABA id (entry.id).
  An event for a number no tenant has connected is dropped.

SIGNATURE SECRET (per tenant):
  The tenant's own app secret (whatsapp_config.app_secret_enc), for a tenant connected through its
  own Meta app; otherwise our platform META_APP_SECRET. No secret = reject. Never skipped.
  The tenant is found from the ids in the body before the signature is checked: nothing is read
  from the database except the tenant map and that tenant's secret until the check passes.

VERIFY TOKEN (GET):
  Our platform META_WEBHOOK_VERIFY_TOKEN, or any connected tenant's saved verify token (the one
  Settings → WhatsApp shows). Meta's GET carries no tenant id, so every connected tenant is checked.
"""

import hashlib
import hmac
import json
import logging

from fastapi import APIRouter, BackgroundTasks, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import select

from config import meta_app_secret, meta_webhook_verify_token
from database import get_public_db_ctx, get_session_for_schema
from models.whatsapp_config import WhatsAppTenantMap
from models.whatsapp_message import WhatsAppMessage
import services.lead_service as lead_svc
from services.crypto import CryptoError, decrypt_secret
from services.lead_access import head_employee_ids
from services.notification_service import create_notification
from services.record_log_service import add_log
from services.whatsapp_config_service import get_config

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

# Larger bodies are refused before they are read in full (wacrm: MAX_WEBHOOK_BODY_BYTES).
MAX_WEBHOOK_BODY_BYTES = 4 * 1024 * 1024


# ── Signature and verify token ────────────────────────────────────────────────

def signature_matches(body: bytes, signature_header: str | None, secret: str) -> bool:
    """
    True when X-Hub-Signature-256 is "sha256=" + HMAC-SHA256(secret, raw body).

    compare_digest runs in constant time, so the comparison does not reveal how many characters
    matched. An empty secret never matches: we fail closed instead of skipping the check.
    """
    if not secret or not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature_header.encode("utf-8"), expected.encode("utf-8"))


def verify_token_matches(stored: str, presented: str) -> bool:
    """Constant-time compare of two tokens of any length (hash both first, as wacrm does)."""
    a = hashlib.sha256(stored.encode("utf-8")).digest()
    b = hashlib.sha256(presented.encode("utf-8")).digest()
    return hmac.compare_digest(a, b)


async def read_capped_body(request: Request, max_bytes: int = MAX_WEBHOOK_BODY_BYTES) -> bytes | None:
    """The raw body, or None when it is larger than max_bytes (declared or actual)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > max_bytes:
        return None
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


# ── Which tenant ──────────────────────────────────────────────────────────────

def _schema_for_phone_number(phone_number_id: str) -> str | None:
    if not phone_number_id:
        return None
    try:
        with get_public_db_ctx() as db:
            return db.scalar(
                select(WhatsAppTenantMap.schema_name).where(WhatsAppTenantMap.phone_number_id == phone_number_id)
            )
    except Exception:
        logger.exception("Error looking up phone number id %s in whatsapp_tenant_map", phone_number_id)
        return None


def _get_schema_for_waba(waba_id: str) -> str | None:
    """The tenant schema that connected this WhatsApp Business Account id, or None."""
    if not waba_id:
        return None
    try:
        with get_public_db_ctx() as db:
            mapped = db.get(WhatsAppTenantMap, waba_id)
            return mapped.schema_name if mapped else None
    except Exception:
        logger.exception("Error looking up WABA %s in whatsapp_tenant_map", waba_id)
        return None


def _schema_for_change(waba_id: str, value: dict, cache: dict) -> str | None:
    """`cache` holds this request's lookups, so a body with many changes reads each id once
    (this runs before the signature check, on data that may be forged)."""
    phone_number_id = str(((value or {}).get("metadata") or {}).get("phone_number_id") or "")
    key = (phone_number_id, waba_id)
    if key not in cache:
        cache[key] = _schema_for_phone_number(phone_number_id) or _get_schema_for_waba(waba_id)
    return cache[key]


def _secret_for_schema(schema: str) -> str:
    """The tenant's own app secret if it saved one, else the platform secret. "" if neither."""
    try:
        with get_session_for_schema(schema) as db:
            cfg = get_config(db)
            if cfg is not None and cfg.app_secret_enc:
                return decrypt_secret(cfg.app_secret_enc)
    except CryptoError:
        logger.error("WhatsApp webhook: app secret for %s cannot be decrypted; using the platform secret", schema)
    except Exception:
        logger.exception("WhatsApp webhook: could not read the app secret for %s", schema)
    return meta_app_secret()


def _connected_schemas() -> list[str]:
    try:
        with get_public_db_ctx() as db:
            return sorted(set(db.scalars(select(WhatsAppTenantMap.schema_name)).all()))
    except Exception:
        logger.exception("Error listing schemas in whatsapp_tenant_map")
        return []


def _tenant_verify_token_matches(presented: str) -> bool:
    for schema in _connected_schemas():
        try:
            with get_session_for_schema(schema) as db:
                cfg = get_config(db)
                if cfg is not None and cfg.verify_token and verify_token_matches(cfg.verify_token, presented):
                    logger.info("WhatsApp webhook verified with the verify token of %s", schema)
                    return True
        except Exception:
            # A tenant whose row cannot be read must not stop the others from verifying.
            logger.exception("WhatsApp webhook: could not read the verify token of %s", schema)
    return False


# ── Webhook verification (GET) ────────────────────────────────────────────────

@router.get(
    "/whatsapp",
    response_class=PlainTextResponse,
    summary="WhatsApp webhook verification (Meta calls this once during setup)",
)
def verify_whatsapp_webhook(
    hub_mode: str = Query(alias="hub.mode", default=""),
    hub_verify_token: str = Query(alias="hub.verify_token", default=""),
    hub_challenge: str = Query(alias="hub.challenge", default=""),
):
    """
    Meta calls this once to check that we own the URL: we echo hub.challenge when the token
    matches the platform token or any connected tenant's saved token.
    """
    if hub_mode != "subscribe" or not hub_challenge or not hub_verify_token:
        return JSONResponse(status_code=400, content={"detail": "Missing verification parameters"})
    platform = meta_webhook_verify_token()
    if (platform and verify_token_matches(platform, hub_verify_token)) or _tenant_verify_token_matches(hub_verify_token):
        logger.info("WhatsApp webhook verified")
        return PlainTextResponse(hub_challenge)
    return JSONResponse(status_code=403, content={"detail": "Verification failed"})


# ── Inbound events (POST) ─────────────────────────────────────────────────────

def _routed_changes(data) -> list[tuple[str, str, dict]]:
    """(schema, waba_id, change value) for every change that belongs to a connected tenant."""
    routed = []
    cache: dict = {}
    if not isinstance(data, dict):
        return routed
    for entry in data.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        waba_id = str(entry.get("id") or "")
        for change in entry.get("changes") or []:
            if not isinstance(change, dict) or not isinstance(change.get("value"), dict):
                continue
            value = change["value"]
            schema = _schema_for_change(waba_id, value, cache)
            if schema:
                routed.append((schema, waba_id, value))
            else:
                logger.warning("WhatsApp webhook: no tenant for WABA %s — event dropped", waba_id)
    return routed


def _signature_ok(body: bytes, signature: str | None, schemas: set[str]) -> bool:
    """
    Every tenant in the request must accept the signature with its secret. One POST comes from one
    Meta app, so in practice there is one secret; two different ones mean a misconfiguration.
    With no connected tenant in the body, the platform secret decides.
    """
    secrets = {_secret_for_schema(s) for s in schemas} if schemas else {meta_app_secret()}
    if "" in secrets:
        logger.error("WhatsApp webhook: no app secret configured (META_APP_SECRET) — request rejected")
        return False
    if len(secrets) > 1:
        logger.error("WhatsApp webhook: one request reached tenants with different app secrets — rejected")
    return all(signature_matches(body, signature, s) for s in secrets)


@router.post("/whatsapp", summary="Receive inbound WhatsApp messages")
async def receive_whatsapp_webhook(request: Request, background_tasks: BackgroundTasks):
    """
    401 for a bad or missing signature, so Meta's delivery dashboard shows the failure instead of
    the events being lost quietly. 413 for an oversized body, 400 for a body that is not JSON.
    Everything else gets 200 at once; saving runs in a background task.
    """
    body = await read_capped_body(request)
    if body is None:
        logger.warning("WhatsApp webhook: rejected oversized payload")
        return JSONResponse(status_code=413, content={"detail": "Payload too large"})
    signature = request.headers.get("X-Hub-Signature-256")

    try:
        data = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        data = None

    routed = _routed_changes(data)
    if not _signature_ok(body, signature, {schema for schema, _, _ in routed}):
        logger.warning("WhatsApp webhook: invalid signature — rejected")
        return JSONResponse(status_code=401, content={"detail": "Invalid signature"})
    if data is None:
        return JSONResponse(status_code=400, content={"detail": "Invalid JSON"})

    for schema, waba_id, value in routed:
        # Receipts (value.statuses) and template status changes are handled from Phase 3.
        for msg in value.get("messages") or []:
            sender_phone = msg.get("from", "")
            if not sender_phone:
                continue
            msg_type = msg.get("type", "")
            msg_text = msg.get("text", {}).get("body", "") if msg_type == "text" else ""

            # Build raw_payload to preserve the original WhatsApp message
            raw_payload = {
                "source": "whatsapp_inbound",
                "waba_id": waba_id,
                "message_id": msg.get("id"),
                "message_type": msg_type,
                "message_text": msg_text,
                "timestamp": msg.get("timestamp"),
            }
            background_tasks.add_task(_process_whatsapp_lead, sender_phone, raw_payload, schema)

    return {"status": "ok"}


def _is_stored(db, wamid: str | None) -> bool:
    """True when Meta re-delivers a message we already saved."""
    if not wamid:
        return False
    return db.scalar(select(WhatsAppMessage.id).where(WhatsAppMessage.wamid == wamid).limit(1)) is not None


def _save_inbound_message(db, lead, raw_payload: dict) -> None:
    """
    Add the customer's message (unread until its status becomes "read") and a bell
    notification for every admin/manager and the lead's assignee. The caller commits.
    """
    db.add(WhatsAppMessage(
        lead_id=lead.id,
        direction="in",
        wamid=raw_payload.get("message_id"),
        content_type=(raw_payload.get("message_type") or "text")[:20],
        body=raw_payload.get("message_text") or None,
        status="received",
    ))

    name = f"{lead.first_name or ''} {lead.last_name or ''}".strip() or lead.phone or "Unknown"
    preview = (raw_payload.get("message_text") or "Sent a media message")[:80]
    recipients = set(head_employee_ids(db))
    if lead.assigned_to:
        recipients.add(lead.assigned_to)
    for recipient_id in recipients:
        create_notification(
            db, recipient_id, "whatsapp_inbound",
            f"New WhatsApp from {name}", f"{name}: {preview}", "lead", lead.id,
        )


def _process_whatsapp_lead(phone: str, raw_payload: dict, schema: str) -> None:
    """
    Background task — saves a WhatsApp message, creating a lead first when the sender is new.

    WHY A BACKGROUND TASK?
      The webhook handler must return quickly (Meta times out after a few seconds).
      DB queries and WhatsApp API calls can take longer, so we defer them.
    """
    from services.whatsapp_service import send_lead_welcome

    try:
        from phone_utils import phone_key as compute_phone_key
        from sqlalchemy import or_
        from sqlalchemy import select

        pk = compute_phone_key(phone) if len(phone) >= 7 else None
        if not pk:
            return

        with get_session_for_schema(schema) as db:
            from models.lead import Lead
            from models.contact import Contact

            # Checked first, so a re-delivery changes nothing at all
            if _is_stored(db, raw_payload.get("message_id")):
                return

            # Check for an existing lead with this phone
            existing_lead = db.scalar(
                select(Lead)
                .where(Lead.phone_key == pk)
                .where(Lead.deleted_at.is_(None))
                .limit(1)
            )

            if existing_lead:
                # They messaged again — update status to "contacted" if still "new"
                if existing_lead.status == "new":
                    existing_lead.status = "contacted"
                    # No actor: the customer caused this change, not an employee
                    add_log(db, "lead", existing_lead.id, "status_changed", None, "new", "contacted")
                _save_inbound_message(db, existing_lead, raw_payload)
                db.commit()
                return  # Don't create a duplicate lead

            # Check for existing contact (they're already in the CRM)
            existing_contact = db.scalar(
                select(Contact)
                .where(Contact.phone_key == pk)
                .where(Contact.deleted_at.is_(None))
                .limit(1)
            )
            if existing_contact:
                return  # Don't create a lead for someone already in contacts

            # New person — create a lead
            lead = lead_svc.create_lead(
                db=db,
                schema=schema,
                first_name="WhatsApp",  # We don't have a name yet
                last_name="Enquiry",
                source_id=5,  # WhatsApp
                phone=phone,
                raw_payload=raw_payload,
                notes=raw_payload.get("message_text") or None,
            )
            _save_inbound_message(db, lead, raw_payload)
            db.commit()
            # Send welcome reply (don't use BackgroundTasks here — we're already in a background task)
            send_lead_welcome(lead.id, schema)

    except Exception:
        logger.exception("Error processing WhatsApp lead for phone %s in schema %s", phone, schema)
