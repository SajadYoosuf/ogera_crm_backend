"""
ContactProduct model — a product attached to a contact (Phase 5).

WHAT IS THIS?
    One row per (contact, product): how many of a product a contact has, a note, and the
    unit price at the moment it was added. The snapshot means later price changes do not
    rewrite what the contact was quoted.

RULES (enforced in services/product_service.py and the database):
    - quantity must be > 0 (CHECK constraint).
    - a product can appear only once per contact (unique (contact_id, product_id)).

MULTI-TENANT:
    Lives in each tenant's PostgreSQL schema.
"""

import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Numeric, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class ContactProduct(Base):
    __tablename__ = "contact_products"
    __table_args__ = (
        UniqueConstraint("contact_id", "product_id", name="uq_contact_products_contact_product"),
        CheckConstraint("quantity > 0", name="ck_contact_products_quantity_positive"),
        Index("idx_contact_products_contact_id", "contact_id"),
        Index("idx_contact_products_product_id", "product_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    contact_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("contacts.id"))
    product_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("products.id"))
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("1"), server_default="1")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Effective unit price (offer price if set, else list price) when the row was added.
    unit_price_snapshot: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    added_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id"), nullable=True)
    added_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
