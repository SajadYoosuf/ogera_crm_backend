"""
Quotations API — consumer quotations for the pipeline Negotiation stage.

All routes under /api/v1/quotations. Tenant comes from the JWT `tenant` claim.
Auth: get_current_user + get_tenant_db on every route.
Access: services/quote_access.py.

Spec: docs/quotations-consumer-spec.md §5.
"""

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth import get_current_user, get_tenant_db
from models import Employee
from schemas.quotation import (
    QuotationCreate,
    QuotationListResponse,
    QuotationReject,
    QuotationResponse,
    QuotationUpdate,
)
from services.quote_access import (
    ensure_can_act,
    ensure_can_edit,
    ensure_can_view,
)
from services.quote_service import (
    accept_quote,
    build_quote_response,
    convert_to_sale,
    create_quote,
    delete_quote,
    get_quote,
    list_quotes,
    reject_quote,
    send_quote,
    update_quote,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/quotations", tags=["quotations"])


def _get_or_404(db: Session, quote_id: int):
    quote = get_quote(db, quote_id)
    if quote is None or quote.status == "deleted":
        raise HTTPException(status_code=404, detail="Quotation not found")
    return quote


# ── Collection ───────────────────────────────────────────────────────────────

@router.get("", response_model=QuotationListResponse, summary="List quotes (staff: own; manager/admin: all)")
def get_quotations(
    contact_id: int | None = Query(None, ge=1, description="Filter to one contact's quotes."),
    status: Literal["draft", "sent", "accepted", "rejected", "expired"] | None = Query(None),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    rows, total = list_quotes(
        db, current_user,
        contact_id=contact_id,
        status=status,
        page=page,
        limit=limit,
    )
    return QuotationListResponse(items=rows, total=total, page=page, limit=limit)


@router.post("", response_model=QuotationResponse, status_code=201, summary="Create a draft quote")
def post_quotation(
    body: QuotationCreate,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    # Access check: staff may only create quotes for their own (assigned/created) contacts.
    # We defer the contact-ownership check to the route level here, using quote_access helpers.
    # Build a lightweight mock so we can reuse can_view before the quote exists.
    from services.quote_access import is_quote_head, _is_assigned_to_contact
    from contact_lookup import get_live_contact
    contact = get_live_contact(db, body.contact_id)
    if not is_quote_head(current_user):
        # Staff: must own the contact.
        if (
            contact.created_by != current_user.id
            and contact.assigned_to != current_user.id
            and not _is_assigned_to_contact(db, body.contact_id, current_user.id)
        ):
            raise HTTPException(
                status_code=403,
                detail="You can only create quotes for contacts assigned to you or that you created.",
            )
    try:
        quote = create_quote(db, current_user, body)
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("create quote — database error: %s", exc)
        raise HTTPException(status_code=503, detail="Server unavailable, please retry in a moment.")
    return build_quote_response(db, quote)


# ── Single quote ─────────────────────────────────────────────────────────────

@router.get("/{quote_id}", response_model=QuotationResponse, summary="Get one quote with items")
def get_quotation(
    quote_id: int,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    quote = _get_or_404(db, quote_id)
    ensure_can_view(db, current_user, quote)
    return build_quote_response(db, quote)


@router.patch("/{quote_id}", response_model=QuotationResponse, summary="Edit a draft quote")
def patch_quotation(
    quote_id: int,
    body: QuotationUpdate,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    quote = _get_or_404(db, quote_id)
    ensure_can_edit(db, current_user, quote)
    try:
        quote = update_quote(db, current_user, quote, body)
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("update quote — database error: %s", exc)
        raise HTTPException(status_code=503, detail="Server unavailable, please retry in a moment.")
    return build_quote_response(db, quote)


@router.delete("/{quote_id}", response_model=QuotationResponse, summary="Soft-delete a draft quote")
def del_quotation(
    quote_id: int,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    quote = _get_or_404(db, quote_id)
    ensure_can_edit(db, current_user, quote)  # edit check includes draft-only
    try:
        quote = delete_quote(db, current_user, quote)
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("delete quote — database error: %s", exc)
        raise HTTPException(status_code=503, detail="Server unavailable, please retry in a moment.")
    return build_quote_response(db, quote)


# ── Status transitions ───────────────────────────────────────────────────────

@router.post("/{quote_id}/send", response_model=QuotationResponse, status_code=200,
             summary="Mark quote as Sent (sets sent_at)")
def post_send(
    quote_id: int,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    quote = _get_or_404(db, quote_id)
    ensure_can_act(db, current_user, quote)
    try:
        quote = send_quote(db, current_user, quote)
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("send quote — database error: %s", exc)
        raise HTTPException(status_code=503, detail="Server unavailable, please retry in a moment.")
    return build_quote_response(db, quote)


@router.post("/{quote_id}/accept", response_model=QuotationResponse, status_code=200,
             summary="Mark quote as Accepted → auto-move contact to won")
def post_accept(
    quote_id: int,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    quote = _get_or_404(db, quote_id)
    ensure_can_act(db, current_user, quote)
    try:
        quote = accept_quote(db, current_user, quote)
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("accept quote — database error: %s", exc)
        raise HTTPException(status_code=503, detail="Server unavailable, please retry in a moment.")
    response = build_quote_response(db, quote)
    # US-A2-02: accept moved the contact to `won`; same semantics as the manual Won move.
    response["sale_prompt"] = True
    return response


@router.post("/{quote_id}/reject", response_model=QuotationResponse, status_code=200,
             summary="Mark quote as Rejected + reject_reason → auto-move to negotiation")
def post_reject(
    quote_id: int,
    body: QuotationReject,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    quote = _get_or_404(db, quote_id)
    ensure_can_act(db, current_user, quote)
    try:
        quote = reject_quote(db, current_user, quote, body.reject_reason)
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("reject quote — database error: %s", exc)
        raise HTTPException(status_code=503, detail="Server unavailable, please retry in a moment.")
    return build_quote_response(db, quote)


@router.post("/{quote_id}/convert-to-sale", response_model=QuotationResponse, status_code=200,
             summary="Create a Sale from an accepted quote (sets sale_id)")
def post_convert(
    quote_id: int,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    quote = _get_or_404(db, quote_id)
    ensure_can_act(db, current_user, quote)
    try:
        quote = convert_to_sale(db, current_user, quote)
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("convert quote to sale — database error: %s", exc)
        raise HTTPException(status_code=503, detail="Server unavailable, please retry in a moment.")
    return build_quote_response(db, quote)


# ── PDF ──────────────────────────────────────────────────────────────────────

@router.get("/{quote_id}/pdf", summary="Stream PDF bytes (501 for MVP — use Next.js route instead)")
def get_pdf(
    quote_id: int,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    """MVP: PDF is generated by the Next.js API route. This endpoint returns 501 to signal
    that the mobile app should use the Next.js route until a reportlab implementation is added."""
    quote = _get_or_404(db, quote_id)
    ensure_can_view(db, current_user, quote)
    raise HTTPException(
        status_code=501,
        detail=(
            "Server-side PDF is not implemented for MVP. "
            "Use the Next.js API route /api/quotations/{id}/pdf to generate the PDF."
        ),
    )
