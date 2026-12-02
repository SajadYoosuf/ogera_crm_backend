"""
Quotation model — a price quote for a consumer contact at the Negotiation stage.

TABLE: quotations (tenant schema). Created by migrations/006_quotations.sql.
Spec: docs/quotations-consumer-spec.md

RULES (enforced in services/quote_service.py and the database):
    - Only contacts in the 'negotiation' pipeline stage should have quotes created.
    - status transitions: draft → sent → accepted/rejected.
      'deleted' is a soft-delete of a draft (sets status = 'deleted').
    - 'expired' is derived at read time (status == 'sent' and valid_until < today).
      The DB row stays 'sent'; the service layer returns 'expired' in the response.
    - Accepting a quote auto-moves the contact to the 'won' stage.
    - Rejecting a quote keeps the contact in 'negotiation'.
    - An accepted quote can be converted once to a Sale (sale_id becomes set).
    - Money totals (subtotal, discount_total, total_amount) are computed by services/money.py.
      total_amount = subtotal - discount_total.
"""

import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


class Quotation(Base):
    __tablename__ = "quotations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'sent', 'accepted', 'rejected', 'expired', 'deleted')",
            name="ck_quotations_status",
        ),
        CheckConstraint(
            "status <> 'rejected' OR (reject_reason IS NOT NULL AND length(trim(reject_reason)) > 0)",
            name="ck_quotations_reject_reason",
        ),
        CheckConstraint("subtotal >= 0", name="ck_quotations_subtotal_nonneg"),
        CheckConstraint("discount_total >= 0", name="ck_quotations_discount_nonneg"),
        CheckConstraint("total_amount >= 0", name="ck_quotations_total_nonneg"),
        Index("idx_quotations_contact_id", "contact_id"),
        Index("idx_quotations_created_by", "created_by"),
        Index("idx_quotations_status", "status"),
        Index("idx_quotations_contact_status", "contact_id", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    quote_no: Mapped[str] = mapped_column(String(32), unique=True)
    contact_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("contacts.id"))
    lead_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("leads.id"), nullable=True)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("employees.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id"), nullable=True)

    status: Mapped[str] = mapped_column(String(16), default="draft", server_default="draft")
    valid_until: Mapped[datetime.date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"), server_default="0")
    discount_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"), server_default="0")
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"), server_default="0")

    sent_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Set when an accepted quote is converted to a sale
    sale_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("sales.id"), nullable=True)

    items: Mapped[list["QuotationItem"]] = relationship(
        "QuotationItem",
        back_populates="quotation",
        cascade="all, delete-orphan",
        order_by="QuotationItem.sort_order, QuotationItem.id",
    )


from models.quotation_item import QuotationItem  # noqa: E402  (registers the mapper for the relationship)
