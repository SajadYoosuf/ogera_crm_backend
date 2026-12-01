"""
SaleItem model — one product line of a sale, with price snapshots.

TABLE: sale_items (tenant schema). Created by migrations/004_sales_module.sql.

RULES (enforced in services/, not in the database):
    - unit_price is copied from products at sale time; later catalogue edits never change it.
    - product_name is copied too, so the line still reads correctly if the product is renamed or deactivated.
    - line_total = quantity * unit_price - discount (Decimal, 2 places; see services/money.py).
"""

from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


class SaleItem(Base):
    __tablename__ = "sale_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_sale_items_quantity_positive"),
        CheckConstraint("unit_price >= 0", name="ck_sale_items_unit_price_nonneg"),
        CheckConstraint("discount >= 0", name="ck_sale_items_discount_nonneg"),
        CheckConstraint("line_total >= 0", name="ck_sale_items_line_total_nonneg"),
        Index("idx_sale_items_sale_id", "sale_id"),
        Index("idx_sale_items_product_id", "product_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    sale_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("sales.id", ondelete="CASCADE"))
    product_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("products.id"), nullable=True)
    product_name: Mapped[str] = mapped_column(String(120))
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    discount: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"), server_default="0")
    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2))

    sale: Mapped["Sale"] = relationship("Sale", back_populates="items")


from models.sale import Sale  # noqa: E402
