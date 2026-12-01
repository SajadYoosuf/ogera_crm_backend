"""
SalePayment model — money received against a sale. Append-only; partial payments allowed.

TABLE: sale_payments (tenant schema). Created by migrations/004_sales_module.sql.

RULES (enforced in services/, not in the database):
    - Rows are never edited or deleted from the API; a wrong amount is corrected by a new entry.
    - The sum of payments may not exceed the sale's total_amount (services/money.py + the payment service).
    - method 'other' needs other_note (also a CHECK in the database).
"""

import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


class SalePayment(Base):
    __tablename__ = "sale_payments"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_sale_payments_amount_positive"),
        CheckConstraint("method IN ('cash', 'upi', 'card', 'bank', 'other')", name="ck_sale_payments_method"),
        CheckConstraint(
            "method <> 'other' OR (other_note IS NOT NULL AND length(trim(other_note)) > 0)",
            name="ck_sale_payments_other_note",
        ),
        Index("idx_sale_payments_sale_id", "sale_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    sale_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("sales.id", ondelete="CASCADE"))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    method: Mapped[str] = mapped_column(String(10))
    other_note: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    paid_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    recorded_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("employees.id"))

    sale: Mapped["Sale"] = relationship("Sale", back_populates="payments")


from models.sale import Sale  # noqa: E402
