"""Sales API: the register list (GET /sales), the new-sale form (customer lookup, create, restore a customer).

Access: any signed-in employee. Which sales they see is decided in services/sales_access.py.
Customer rules are in services/customer_resolution.py; the create transaction is in services/sale_create_service.py.
"""

import datetime
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth import get_current_user, get_tenant_db
from models import Employee
from schemas.sale import (
    CustomerLookupResponse,
    CustomerRestoreResponse,
    SaleCreate,
    SaleCreateResponse,
    SaleDetail,
    SaleItemsReplace,
    SaleListResponse,
    SalePaymentIn,
    SaleStatusChange,
)
from services.customer_resolution import lookup_customer, normalise_phone_key, restore_customer
from services.sale_create_service import create_sale, sale_money_summary
from services.sale_detail_service import change_status, get_sale_detail, record_payment, replace_items
from services.sale_service import list_sales

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sales", tags=["sales"])


@router.get("", response_model=SaleListResponse, summary="Sales register: filter, search, sort and page")
def get_sales(
    branch_id: int | None = Query(None, ge=1, description="Admin and manager only. Ignored for staff, whose branch is fixed."),
    order_status: Literal["placed", "confirmed", "delivered", "cancelled"] | None = Query(None),
    payment_status: Literal["unpaid", "partial", "paid"] | None = Query(None),
    source: Literal["pipeline", "direct"] | None = Query(None),
    date_from: datetime.date | None = Query(None, alias="from", description="First sale date (IST), inclusive"),
    date_to: datetime.date | None = Query(None, alias="to", description="Last sale date (IST), inclusive"),
    q: str | None = Query(None, max_length=120, description="Matches sale number, customer name or phone"),
    sort_by: Literal["sold_at", "total_amount"] = Query("sold_at"),
    sort_dir: Literal["asc", "desc"] = Query("desc"),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="The 'from' date is after the 'to' date.")

    rows, total = list_sales(
        db,
        current_user,
        branch_id=branch_id,
        order_status=order_status,
        payment_status_filter=payment_status,
        source=source,
        date_from=date_from,
        date_to=date_to,
        q=q,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=page,
        limit=limit,
    )
    return SaleListResponse(items=rows, total=total, page=page, limit=limit)


@router.get("/customer-lookup", response_model=CustomerLookupResponse, summary="What does this phone number belong to?")
def get_customer_lookup(
    phone: str = Query(..., min_length=3, max_length=30),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    try:
        return lookup_customer(db, phone)
    except ValueError:
        raise HTTPException(status_code=422, detail="Enter a valid phone number, 7 to 15 digits.")


@router.post("", response_model=SaleCreateResponse, status_code=201, summary="Create a sale")
def post_sale(
    body: SaleCreate,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    try:
        normalise_phone_key(body.phone)
    except ValueError:
        raise HTTPException(status_code=422, detail="Enter a valid phone number, 7 to 15 digits.")
    try:
        sale, match, replayed = create_sale(db, current_user, body)
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("create sale — database error: %s", exc)
        raise HTTPException(status_code=503, detail="Server unavailable, please retry in a moment.")
    return SaleCreateResponse(
        id=sale.id,
        sale_no=sale.sale_no,
        contact_id=sale.contact_id,
        lead_id=sale.lead_id,
        branch_id=sale.branch_id,
        source=sale.source,
        order_status=sale.order_status,
        sold_at=sale.sold_at,
        customer_match=match,
        replayed=replayed,
        **sale_money_summary(db, sale),
    )


@router.post("/customers/{contact_id}/restore", response_model=CustomerRestoreResponse, summary="Restore a deleted customer")
def post_restore_customer(
    contact_id: int,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    try:
        contact = restore_customer(db, current_user, contact_id)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("restore customer — database error: %s", exc)
        raise HTTPException(status_code=503, detail="Server unavailable, please retry in a moment.")
    return CustomerRestoreResponse(id=contact.id, name=contact.name, phone=contact.phone)


# ── Sale detail and changes (BE-16 to BE-20) ─────────────────────────────────

def _change_then_read(db: Session, change, employee: Employee, sale_id: int, *args) -> dict:
    """Run one change, commit it, and return the sale as it now stands. Rule failures roll back."""
    try:
        change(db, employee, sale_id, *args)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("sale change — database error: %s", exc)
        raise HTTPException(status_code=503, detail="Server unavailable, please retry in a moment.")
    return get_sale_detail(db, employee, sale_id)


@router.get("/{sale_id}", response_model=SaleDetail, summary="One sale: items, payments, balance and history")
def get_sale(
    sale_id: int,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    return get_sale_detail(db, current_user, sale_id)


@router.post("/{sale_id}/payments", response_model=SaleDetail, status_code=201, summary="Record a payment")
def post_sale_payment(
    sale_id: int,
    body: SalePaymentIn,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    return _change_then_read(db, record_payment, current_user, sale_id, body)


@router.patch("/{sale_id}/status", response_model=SaleDetail, summary="Move the order status forward, or cancel")
def patch_sale_status(
    sale_id: int,
    body: SaleStatusChange,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    return _change_then_read(db, change_status, current_user, sale_id, body)


@router.patch("/{sale_id}/items", response_model=SaleDetail, summary="Replace the items (placed or confirmed only)")
def patch_sale_items(
    sale_id: int,
    body: SaleItemsReplace,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    return _change_then_read(db, replace_items, current_user, sale_id, body)
