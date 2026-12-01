"""Sales register API. Read-only so far: the list (GET /sales). Create and detail come in later sections.

Access: any signed-in employee. Which sales they see is decided in services/sales_access.py.
"""

import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from auth import get_current_user, get_tenant_db
from models import Employee
from schemas.sale import SaleListResponse
from services.sale_service import list_sales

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
