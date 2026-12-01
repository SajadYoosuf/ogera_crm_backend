"""
SaleSequence model — per-branch, per-year counter that allocates sales.sale_no without gaps.

TABLE: sale_sequences (tenant schema). Created by migrations/004_sales_module.sql.

RULES (enforced in services/, not in the database):
    - Allocate with SELECT ... FOR UPDATE on the (branch_id, year) row, then increment last_no
      in the same transaction. Create the row on first use.
"""

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class SaleSequence(Base):
    __tablename__ = "sale_sequences"
    __table_args__ = (
        CheckConstraint("last_no >= 0", name="ck_sale_sequences_last_no_nonneg"),
    )

    branch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("branches.id"), primary_key=True)
    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_no: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
