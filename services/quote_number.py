"""
Allocate the next quotation number for a given year.

Format: QT-{YYYY}-{NNNN}  e.g. QT-2026-0001

RULES:
    - One quote_sequences row per year. Created on first use.
    - SELECT ... FOR UPDATE locks the row so concurrent requests never get the same number.
    - Gaps are impossible: last_seq is incremented inside the same transaction as the quote INSERT.
    - The caller owns the transaction and the commit.
"""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.quote_sequence import QuoteSequence


def next_quote_no(db: Session, year: int) -> str:
    """Return the next QT-YYYY-NNNN string and increment the counter.

    Must be called within an open transaction. The caller commits.
    """
    row = db.scalar(
        select(QuoteSequence)
        .where(QuoteSequence.year == year)
        .with_for_update()
    )
    if row is None:
        # First quote of this year — create the sequence row.
        try:
            with db.begin_nested():
                db.add(QuoteSequence(year=year, last_seq=0))
                db.flush()
        except IntegrityError:
            pass  # Another concurrent request created it first; lock it below.
        row = db.scalar(
            select(QuoteSequence)
            .where(QuoteSequence.year == year)
            .with_for_update()
        )
    row.last_seq += 1
    return f"QT-{year}-{row.last_seq:04d}"
