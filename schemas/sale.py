"""Response shapes for the sales register (GET /sales). Money is sent as a 2-place decimal string."""

import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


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


# ── New sale (POST /sales) and customer lookup ───────────────────────────────

class SaleLineIn(BaseModel):
    # Catalogue line when product_id is set (name is then taken from the product). Free text otherwise.
    product_id: int | None = Field(None, ge=1)
    name: str | None = Field(None, max_length=120)
    quantity: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    unit_price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    discount: Decimal = Field(default=Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    # Required by the service when unit_price differs from the catalogue price.
    price_override_reason: str | None = Field(None, max_length=200)


class SalePaymentIn(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    method: Literal["cash", "upi", "card", "bank", "other"]
    other_note: str | None = Field(None, max_length=120)
    reference: str | None = Field(None, max_length=120)


class SaleCreate(BaseModel):
    phone: str = Field(min_length=7, max_length=20)
    # Required only when the phone matches no customer or open lead.
    name: str | None = Field(None, max_length=150)
    contact_id: int | None = Field(None, ge=1)
    lead_id: int | None = Field(None, ge=1)
    branch_id: int = Field(ge=1)
    source: Literal["pipeline", "direct"]
    items: list[SaleLineIn] = Field(max_length=50)
    payments: list[SalePaymentIn] = Field(default_factory=list, max_length=20)
    # Manager and admin only.
    sold_at: datetime.datetime | None = None
    notes: str | None = Field(None, max_length=2000)
    idempotency_key: str = Field(min_length=8, max_length=64)


class SaleMoney(BaseModel):
    total_amount: str
    paid_amount: str
    balance_due: str
    payment_status: Literal["unpaid", "partial", "paid"]


class SaleCreateResponse(SaleMoney):
    id: int
    sale_no: str
    contact_id: int
    lead_id: int | None
    branch_id: int
    source: Literal["pipeline", "direct"]
    order_status: Literal["placed", "confirmed", "delivered", "cancelled"]
    sold_at: datetime.datetime
    # contact = existing customer, lead = open lead converted, new = new customer created
    customer_match: Literal["contact", "lead", "new"]
    # True when the idempotency key had already created this sale (nothing new was written).
    replayed: bool


class CustomerLookupResponse(BaseModel):
    # contact: customer card (live or deleted). lead: open lead card. Both are None for status "none".
    status: Literal["none", "contact", "lead", "deleted_contact"]
    contact: dict | None = None
    lead: dict | None = None


class CustomerRestoreResponse(BaseModel):
    id: int
    name: str | None
    phone: str


# ── Sale detail, payments, status and items (GET/POST/PATCH /sales/{id}...) ──

class SaleDetailItem(BaseModel):
    id: int
    product_id: int | None
    product_name: str
    quantity: str
    unit_price: str
    discount: str
    line_total: str


class SaleDetailPayment(BaseModel):
    id: int
    amount: str
    method: Literal["cash", "upi", "card", "bank", "other"]
    other_note: str | None
    reference: str | None
    paid_at: datetime.datetime
    recorded_by: SaleRef


class SaleDetailHistory(BaseModel):
    id: int
    entity_type: str
    action: str
    actor: SaleRef | None
    old_value: str | None
    new_value: str | None
    created_at: datetime.datetime


class SaleDetailActions(BaseModel):
    # What the signed-in user may do right now. The server enforces the same rules on every call.
    can_record_payment: bool
    can_cancel: bool
    can_edit_items: bool
    # Forward moves only; cancel is separate (can_cancel).
    next_statuses: list[Literal["confirmed", "delivered"]]


class SaleDetail(BaseModel):
    id: int
    sale_no: str
    sold_at: datetime.datetime
    source: Literal["pipeline", "direct"]
    order_status: Literal["placed", "confirmed", "delivered", "cancelled"]
    cancel_reason: str | None
    notes: str | None
    branch: SaleRef
    created_by: SaleRef
    customer: SaleCustomer
    items: list[SaleDetailItem]
    subtotal: str
    discount_total: str
    total_amount: str
    paid_amount: str
    balance_due: str
    payment_status: Literal["unpaid", "partial", "paid"]
    payments: list[SaleDetailPayment]
    history: list[SaleDetailHistory]
    actions: SaleDetailActions


class SaleStatusChange(BaseModel):
    order_status: Literal["confirmed", "delivered", "cancelled"]
    # Required when order_status is 'cancelled' (manager and admin only).
    cancel_reason: str | None = Field(None, max_length=500)


class SaleItemsReplace(BaseModel):
    items: list[SaleLineIn] = Field(min_length=1, max_length=50)


# ── Contact sales history (US-1) ─────────────────────────────────────────────

class ContactSalesSummary(BaseModel):
    total_count: int
    lifetime_value: str   # Decimal → "NNNN.NN"
    outstanding_balance: str


class ContactSalesResponse(BaseModel):
    summary: ContactSalesSummary
    items: list[SaleListItem]


# ── Sale prefill from the pipeline (BE-24) ────────────────────────────────────

class SalePrefillItem(BaseModel):
    product_id: int
    product_name: str
    product_is_active: bool
    quantity: Decimal
    # Notes on the contact's product line; the new-sale form carries them into the sale notes.
    notes: str | None = None
    list_price: Decimal
    offer_price: Decimal | None
    # The price the contact is quoted now: offer price if set, otherwise list price.
    unit_price: Decimal


class SalePrefillResponse(BaseModel):
    contact_id: int
    name: str
    phone: str
    items: list[SalePrefillItem]
    # True when the contact has reached Won. The form should still check before saving (BE-25).
    has_won: bool
