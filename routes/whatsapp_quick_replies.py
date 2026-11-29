"""
WhatsApp quick replies — saved reply snippets that staff insert by typing /shortcut.

  GET    /whatsapp/quick-replies        — list (all authenticated staff)
  POST   /whatsapp/quick-replies        — create (admin / manager)
  PATCH  /whatsapp/quick-replies/{id}  — edit   (admin / manager)
  DELETE /whatsapp/quick-replies/{id}  — delete (admin / manager)
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from auth import get_current_user, get_tenant_db
from models.employee import Employee
from models.whatsapp_quick_reply import WhatsAppQuickReply
from services.permissions import require_permission

router = APIRouter(prefix="/whatsapp/quick-replies", tags=["whatsapp-quick-replies"])


class QuickReplyInput(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    shortcut: str = Field(min_length=1, max_length=30, pattern=r"^[a-z0-9_-]+$")
    body: str = Field(min_length=1)


def _to_dict(qr: WhatsAppQuickReply) -> dict:
    return {
        "id": qr.id,
        "title": qr.title,
        "shortcut": qr.shortcut,
        "body": qr.body,
        "created_by": qr.created_by,
        "created_at": qr.created_at.isoformat() if qr.created_at else None,
        "updated_at": qr.updated_at.isoformat() if qr.updated_at else None,
    }


def _get_or_404(db: Session, qr_id: int) -> WhatsAppQuickReply:
    row = db.get(WhatsAppQuickReply, qr_id)
    if not row:
        raise HTTPException(status_code=404, detail="Quick reply not found")
    return row


@router.get("", summary="List quick replies")
def list_quick_replies(
    db: Session = Depends(get_tenant_db),
    _: Employee = Depends(get_current_user),
):
    rows = db.execute(select(WhatsAppQuickReply).order_by(WhatsAppQuickReply.shortcut)).scalars().all()
    return {"items": [_to_dict(r) for r in rows]}


@router.post("", status_code=201, summary="Create quick reply")
def create_quick_reply(
    body: QuickReplyInput,
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(require_permission("whatsapp_settings", "c")),
):
    existing = db.execute(
        select(WhatsAppQuickReply).where(WhatsAppQuickReply.shortcut == body.shortcut)
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail=f"Shortcut '/{body.shortcut}' is already taken")
    row = WhatsAppQuickReply(title=body.title, shortcut=body.shortcut, body=body.body, created_by=current_user.id)
    db.add(row)
    db.commit()
    db.refresh(row)
    return _to_dict(row)


@router.patch("/{qr_id}", summary="Edit quick reply")
def update_quick_reply(
    qr_id: int,
    body: QuickReplyInput,
    db: Session = Depends(get_tenant_db),
    _: Employee = Depends(require_permission("whatsapp_settings", "u")),
):
    row = _get_or_404(db, qr_id)
    conflict = db.execute(
        select(WhatsAppQuickReply).where(
            WhatsAppQuickReply.shortcut == body.shortcut,
            WhatsAppQuickReply.id != qr_id,
        )
    ).scalar_one_or_none()
    if conflict:
        raise HTTPException(status_code=409, detail=f"Shortcut '/{body.shortcut}' is already taken")
    row.title = body.title
    row.shortcut = body.shortcut
    row.body = body.body
    db.commit()
    db.refresh(row)
    return _to_dict(row)


@router.delete("/{qr_id}", status_code=204, summary="Delete quick reply")
def delete_quick_reply(
    qr_id: int,
    db: Session = Depends(get_tenant_db),
    _: Employee = Depends(require_permission("whatsapp_settings", "d")),
):
    row = _get_or_404(db, qr_id)
    db.delete(row)
    db.commit()
