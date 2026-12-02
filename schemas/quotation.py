"""Pydantic request and response schemas for the quotations API.

Spec: docs/quotations-consumer-spec.md §6.
"""

import datetime
from decimal import Decimal

from pydantic import BaseModel, Field


# ── Request schemas ──────────────────────────────────────────────────────────

class QuotationItemCreate(BaseModel):
    product_id: int | None = Field(None, ge=1)
    product_name: str = Field(..., min_length=1, max_length=120)
    quantity: Decimal = Field(..., gt=0, max_digits=12, decimal_places=2)
    unit_price: Decimal = Field(..., ge=0, max_digits=12, decimal_places=2)
    discount: Decimal = Field(default=Decimal("0"), ge=0, max_digits=12, decimal_places=2)


class QuotationCreate(BaseModel):
    contact_id: int = Field(..., ge=1)
    lead_id: int | None = Field(None, ge=1)
    items: list[QuotationItemCreate] = Field(..., min_length=1)
    notes: str | None = Field(None, max_length=2000)
    valid_until: datetime.date | None = None


class QuotationUpdate(BaseModel):
    items: list[QuotationItemCreate] | None = Field(None, min_length=1)
    notes: str | None = Field(None, max_length=2000)
    valid_until: datetime.date | None = None


class QuotationReject(BaseModel):
    reject_reason: str = Field(..., min_length=1, max_length=500,
                               description="Why the customer rejected the quote.")


# ── Response schemas ─────────────────────────────────────────────────────────

class QuotationItemResponse(BaseModel):
    id: int
    product_id: int | None
    product_name: str
    quantity: Decimal
    unit_price: Decimal
    discount: Decimal
    line_total: Decimal
    sort_order: int

    model_config = {"from_attributes": True}


class QuotationResponse(BaseModel):
    id: int
    quote_no: str
    contact_id: int
    contact_name: str            # joined at response time
    lead_id: int | None
    created_by: int
    created_by_name: str         # joined at response time
    # 'expired' may be returned even when the DB status is 'sent'
    status: str
    valid_until: datetime.date | None
    notes: str | None
    reject_reason: str | None
    subtotal: Decimal
    discount_total: Decimal
    total_amount: Decimal
    sent_at: datetime.datetime | None
    accepted_at: datetime.datetime | None
    rejected_at: datetime.datetime | None
    created_at: datetime.datetime
    sale_id: int | None
    items: list[QuotationItemResponse]
    # US-A2-02: True only in the POST /accept response. The contact has just moved to `won`
    # and the frontend should offer to create a sale. Creates nothing.
    sale_prompt: bool = False

    model_config = {"from_attributes": True}


class QuotationListItem(BaseModel):
    id: int
    quote_no: str
    contact_id: int
    contact_name: str
    status: str
    total_amount: Decimal
    valid_until: datetime.date | None
    created_by: int
    created_by_name: str
    created_at: datetime.datetime
    sale_id: int | None

    model_config = {"from_attributes": True}


class QuotationListResponse(BaseModel):
    items: list[QuotationListItem]
    total: int
    page: int
    limit: int
