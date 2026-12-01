"""Response shapes for the sales register (GET /sales). Money is sent as a 2-place decimal string."""

import datetime
from typing import Literal

from pydantic import BaseModel


class SaleCustomer(BaseModel):
    id: int
    name: str | None
    phone: str


class SaleRef(BaseModel):
    id: int
    name: str | None


class SaleListItem(BaseModel):
    id: int
    sale_no: str
    sold_at: datetime.datetime
    source: Literal["pipeline", "direct"]
    order_status: Literal["placed", "confirmed", "delivered", "cancelled"]
    customer: SaleCustomer
    branch: SaleRef
    created_by: SaleRef
    # e.g. "Steel Tank 1000L ×2, Stand ×1 +1 more". Built from the sale's lines.
    items_summary: str
    item_count: int
    total_amount: str
    paid_amount: str
    balance_due: str
    payment_status: Literal["unpaid", "partial", "paid"]
    cancel_reason: str | None


class SaleListResponse(BaseModel):
    items: list[SaleListItem]
    total: int
    page: int
    limit: int
