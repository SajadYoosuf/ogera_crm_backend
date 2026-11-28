"""
Delivery receipts for messages we sent: Meta's status webhooks (sent / delivered / read / failed).

Ported from wacrm `src/lib/whatsapp/message-status.ts` and `message-status-sync.ts`
(MIT, © 2026 Arnas Donauskas).

ORDERING RULE (wacrm's ladder)
  A status only moves forward: sent → delivered → read. 'failed' is accepted only from 'sent'
  (wacrm also has 'sending'; we save a message only after Meta accepted it, so it starts at 'sent').
  Meta can deliver webhooks out of order, so a late 'delivered' never undoes 'read'.

EARLY RECEIPTS
  A receipt can arrive before the row for its message is saved (the send and the webhook race).
  It is parked in whatsapp_pending_statuses and applied when the message is saved
  (apply_pending). wacrm keeps one parked row per (wamid, status); our table has one row per wamid,
  so it keeps the furthest status reachable, with the failure details if that status is 'failed'.
  Parked rows older than 24 hours are removed.

Differences from wacrm: no account_id filter (the session is already on the tenant schema); the times
Meta reports are stored in sent_at / delivered_at / read_at; failures keep Meta's code and the clearest
text it gives (error_data.details, else message, else title).
"""
import datetime
import logging
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from models.whatsapp_conversation import WhatsAppConversation
from models.whatsapp_message import WhatsAppMessage
from models.whatsapp_pending_status import WhatsAppPendingStatus

logger = logging.getLogger(__name__)

MESSAGE_STATUSES = ("sent", "delivered", "read", "failed")
_SUCCESS_LADDER = ("sent", "delivered", "read")
_FAILABLE_FROM = ("sent",)
PENDING_TTL = datetime.timedelta(hours=24)
_TIME_COLUMN = {"sent": "sent_at", "delivered": "delivered_at", "read": "read_at"}


def can_advance(current: str, incoming: str) -> bool:
    if incoming not in MESSAGE_STATUSES or current not in MESSAGE_STATUSES:
        return False
    if incoming == "failed":
        return current in _FAILABLE_FROM
    if current == "failed":
        return False
    return _SUCCESS_LADDER.index(incoming) > _SUCCESS_LADDER.index(current)


def furthest_reachable(current: str, candidates: list[str]) -> str | None:
    """Apply the candidates in ladder order and return where that ends, or None if nothing moved."""
    def order(status: str) -> int:
        return _SUCCESS_LADDER.index(status) if status in _SUCCESS_LADDER else len(_SUCCESS_LADDER)

    reached, moved = current, False
    for candidate in sorted(candidates, key=order):
        if can_advance(reached, candidate):
            reached, moved = candidate, True
    return reached if moved else None


@dataclass
class Failure:
    code: str | None
    message: str | None


def failure_from_webhook(status: dict) -> Failure | None:
    """Meta's reason for a failed send: the first entry of `errors`, only on 'failed'."""
    if status.get("status") != "failed":
        return None
    errors = status.get("errors") or []
    if not errors or not isinstance(errors[0], dict):
        return Failure(code=None, message=None)
    err = errors[0]
    details = (err.get("error_data") or {}).get("details") if isinstance(err.get("error_data"), dict) else None
    code = err.get("code")
    return Failure(
        code=str(code)[:20] if code is not None else None,
        message=(details or err.get("message") or err.get("title") or None),
    )


def _time_from_webhook(timestamp) -> datetime.datetime:
    try:
        return datetime.datetime.fromtimestamp(int(timestamp), tz=datetime.timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return datetime.datetime.now(datetime.timezone.utc)


def _advance(db: Session, msg: WhatsAppMessage, status: str, failure: Failure | None, at: datetime.datetime) -> bool:
    if not can_advance(msg.status, status):
        return False
    msg.status = status
    column = _TIME_COLUMN.get(status)
    if column and getattr(msg, column) is None:
        setattr(msg, column, at)
    if status == "failed" and failure is not None:
        msg.error_code = failure.code
        msg.error_message = failure.message
    if msg.conversation_id:
        conv = db.get(WhatsAppConversation, msg.conversation_id)
        if conv is not None:
            conv.updated_at = datetime.datetime.now(datetime.timezone.utc)  # list polling sees the new ticks
    return True


def _park(db: Session, wamid: str, status: str, failure: Failure | None, at: datetime.datetime) -> None:
    row = db.get(WhatsAppPendingStatus, wamid)
    if row is None:
        db.add(WhatsAppPendingStatus(
            wamid=wamid, status=status, occurred_at=at,
            error_code=failure.code if failure else None, error_message=failure.message if failure else None,
        ))
    elif can_advance(row.status, status):
        row.status = status
        row.occurred_at = at
        row.error_code = failure.code if failure else None
        row.error_message = failure.message if failure else None
    cutoff = datetime.datetime.now(datetime.timezone.utc) - PENDING_TTL
    # A plain SQL delete: do not compare the rows already loaded in Python (SQLite returns naive times)
    db.execute(
        delete(WhatsAppPendingStatus).where(WhatsAppPendingStatus.created_at < cutoff)
        .execution_options(synchronize_session=False)
    )


def apply_status(db: Session, status: dict) -> bool:
    """
    Apply one entry of a webhook's `value.statuses`. Returns True when a saved message changed.
    Unknown statuses are ignored. A receipt for a message we have not saved yet is parked. The caller commits.
    """
    wamid, value = status.get("id"), status.get("status")
    if not wamid or value not in MESSAGE_STATUSES:
        return False
    failure = failure_from_webhook(status)
    at = _time_from_webhook(status.get("timestamp"))
    if failure is not None:
        logger.warning("WhatsApp message %s failed: [%s] %s", wamid, failure.code, failure.message)
    msg = db.scalar(select(WhatsAppMessage).where(WhatsAppMessage.wamid == wamid, WhatsAppMessage.direction == "out"))
    if msg is None:
        _park(db, wamid, value, failure, at)
        return False
    return _advance(db, msg, value, failure, at)


def apply_pending(db: Session, msg: WhatsAppMessage) -> bool:
    """Apply a parked receipt to a message that was just saved, then drop it. The caller commits."""
    if not msg.wamid:
        return False
    row = db.get(WhatsAppPendingStatus, msg.wamid)
    if row is None:
        return False
    target = furthest_reachable(msg.status, [row.status])
    changed = False
    if target is not None:
        failure = Failure(row.error_code, row.error_message) if target == "failed" else None
        changed = _advance(db, msg, target, failure, row.occurred_at)
    db.delete(row)
    return changed
