"""
Expense model — maps to the `expenses` table in each tenant schema.

An expense is a cost claim submitted by a field employee (petrol, food, etc.)
and reviewed (approved or rejected) by a manager or admin.
"""

import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


class Expense(Base):
    __tablename__ = "expenses"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    employee_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    bill_photo_url: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    employee: Mapped["Employee | None"] = relationship("Employee", foreign_keys=[employee_id], lazy="select")
    reviewer: Mapped["Employee | None"] = relationship("Employee", foreign_keys=[reviewed_by], lazy="select")

    __table_args__ = (
        CheckConstraint("amount >= 0", name="expenses_amount_check"),
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="expenses_status_check"),
        Index("idx_expenses_employee", "employee_id"),
        Index("idx_expenses_status",   "status"),
        Index("idx_expenses_created",  "created_at"),
    )
