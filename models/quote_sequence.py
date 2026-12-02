"""
QuoteSequence model — per-year counter that allocates quotations.quote_no (QT-YYYY-NNNN) without gaps.

TABLE: quote_sequences (tenant schema). Created by migrations/006_quotations.sql.

RULES (enforced in services/, not in the database):
    - Allocate with SELECT ... FOR UPDATE on the year row, then increment last_seq in the same
      transaction. Create the row on first use (services/quote_number.py).
"""

from sqlalchemy import BigInteger, CheckConstraint, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class QuoteSequence(Base):
    __tablename__ = "quote_sequences"
    __table_args__ = (
        UniqueConstraint("year", name="uq_quote_sequences_year"),
        CheckConstraint("last_seq >= 0", name="ck_quote_sequences_last_seq_nonneg"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    year: Mapped[int] = mapped_column(Integer)
    last_seq: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
