"""
QuotationItem model — one product line of a quote, with price snapshots.

TABLE: quotation_items (tenant schema). Created by migrations/006_quotations.sql.

RULES (enforced in services/, not in the database):
    - product_name and unit_price are snapshotted from contact_products at quote creation time.
      Later catalogue changes do not affect the quote.
    - line_total = quantity * unit_price - discount (Decimal, 2 places; see services/money.py).
    - product_id may be null for free-text custom items.
    - sort_order controls display order on the quote (ascending = top-to-bottom).
"""

from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


class QuotationItem(Base):
    __tablename__ = "quotation_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_quotation_items_quantity_positive"),
        CheckConstraint("unit_price >= 0", name="ck_quotation_items_unit_price_nonneg"),
        CheckConstraint("discount >= 0", name="ck_quotation_items_discount_nonneg"),
        CheckConstraint("line_total >= 0", name="ck_quotation_items_line_total_nonneg"),
        # NOTE: the DB-level line_total equality check from the spec is not enforced at the
        # ORM layer because ROUND() semantics vary. The service (services/money.py line_total())
        # computes and sets it before every insert/update.
        Index("idx_quotation_items_quotation_id", "quotation_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    quotation_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("quotations.id", ondelete="CASCADE"))
    product_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("products.id"), nullable=True)
    product_name: Mapped[str] = mapped_column(String(120))
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    discount: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"), server_default="0")
    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    quotation: Mapped["Quotation"] = relationship("Quotation", back_populates="items")


from models.quotation import Quotation  # noqa: E402
