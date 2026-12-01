"""
Sale model — one sales order (direct, or created from a won pipeline stage).

TABLE: sales (tenant schema). Created by migrations/004_sales_module.sql.

RULES (enforced in services/, not in the database):
    - total_amount = subtotal - discount_total. Computed with Decimal in services/money.py.
    - payment status (unpaid / partial / paid) is NOT stored. It is derived from
      total_amount minus SUM(sale_payments.amount).
    - visibility: services/sales_access.py (staff see their own branch's sales they created;
      admin and manager see every branch).
    - order_status 'cancelled' needs a cancel_reason (also a CHECK in the database).
"""

import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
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


class Sale(Base):
    __tablename__ = "sales"
    __table_args__ = (
        CheckConstraint("source IN ('pipeline', 'direct')", name="ck_sales_source"),
        CheckConstraint(
            "order_status IN ('placed', 'confirmed', 'delivered', 'cancelled')",
            name="ck_sales_order_status",
        ),
        CheckConstraint("subtotal >= 0", name="ck_sales_subtotal_nonneg"),
        CheckConstraint("discount_total >= 0", name="ck_sales_discount_nonneg"),
        CheckConstraint("total_amount >= 0", name="ck_sales_total_nonneg"),
        CheckConstraint(
            "order_status <> 'cancelled' OR (cancel_reason IS NOT NULL AND length(trim(cancel_reason)) > 0)",
            name="ck_sales_cancel_reason",
        ),
        Index("idx_sales_branch_sold_at", "branch_id", "sold_at"),
        Index("idx_sales_order_status", "order_status"),
        Index("idx_sales_source", "source"),
        Index("idx_sales_created_by", "created_by"),
        Index("idx_sales_contact_sold_at", "contact_id", "sold_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # Human-readable number per branch and year, allocated through sale_sequences.
    sale_no: Mapped[str] = mapped_column(String(32), unique=True)
    contact_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("contacts.id"))
    lead_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("leads.id"), nullable=True)
    branch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("branches.id"))
    source: Mapped[str] = mapped_column(String(10))
    order_status: Mapped[str] = mapped_column(String(12), default="placed", server_default="placed")
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"), server_default="0")
    discount_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"), server_default="0")
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"), server_default="0")
    sold_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("employees.id"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Client-supplied key so a double-submitted create returns the same sale.
    idempotency_key: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)

    items: Mapped[list["SaleItem"]] = relationship(
        "SaleItem", back_populates="sale", cascade="all, delete-orphan", order_by="SaleItem.id"
    )
    payments: Mapped[list["SalePayment"]] = relationship(
        "SalePayment", back_populates="sale", cascade="all, delete-orphan", order_by="SalePayment.id"
    )


from models.sale_item import SaleItem  # noqa: E402  (registers the mapper for the relationship)
from models.sale_payment import SalePayment  # noqa: E402
