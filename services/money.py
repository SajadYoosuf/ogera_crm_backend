"""
Money arithmetic for sales. Every amount is a Decimal rounded to 2 places (ROUND_HALF_UP).

WHY
    Floats drift (0.1 + 0.2 != 0.3). Amounts are stored in NUMERIC(12,2), so the Python side must
    use the same precision or totals and payment balances will disagree with the database.

RULES
    - Never pass a float into the money helpers without going through to_money(), which converts
      floats via str() so 0.1 stays 0.1.
    - line_total = quantity * unit_price - discount; a line can never go below zero.
    - sale totals: subtotal = sum(quantity * unit_price), discount_total = sum(discount),
      total = subtotal - discount_total.
    - payment status is derived, never stored: unpaid / partial / paid (see payment_status).
"""

from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal, NamedTuple

CENT = Decimal("0.01")
ZERO = Decimal("0.00")

PaymentStatus = Literal["unpaid", "partial", "paid"]


def to_money(value: object) -> Decimal:
    """Convert int, str, float or Decimal to a 2-place Decimal. Raises ValueError for anything else."""
    if isinstance(value, bool):
        raise ValueError("boolean is not a money amount")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, (int, str)):
        try:
            number = Decimal(value)
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"not a money amount: {value!r}") from exc
    elif isinstance(value, float):
        try:
            number = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"not a money amount: {value!r}") from exc
    else:
        raise ValueError(f"not a money amount: {value!r}")
    if not number.is_finite():
        raise ValueError("money amounts must be finite")
    return number.quantize(CENT, rounding=ROUND_HALF_UP)


def line_total(quantity: object, unit_price: object, discount: object = ZERO) -> Decimal:
    """quantity * unit_price - discount, rounded to 2 places. Raises ValueError if the result is negative."""
    qty = Decimal(str(quantity)) if not isinstance(quantity, Decimal) else quantity
    if not qty.is_finite() or qty <= 0:
        raise ValueError("quantity must be greater than zero")
    price = to_money(unit_price)
    off = to_money(discount)
    if price < 0:
        raise ValueError("unit price cannot be negative")
    if off < 0:
        raise ValueError("discount cannot be negative")
    total = (qty * price - off).quantize(CENT, rounding=ROUND_HALF_UP)
    if total < 0:
        raise ValueError("discount is larger than the line amount")
    return total


class SaleTotals(NamedTuple):
    subtotal: Decimal
    discount_total: Decimal
    total_amount: Decimal


def sale_totals(lines: Iterable[tuple[object, object, object]]) -> SaleTotals:
    """Totals for (quantity, unit_price, discount) lines. Each line is checked with line_total()."""
    subtotal = ZERO
    discount_total = ZERO
    for quantity, unit_price, discount in lines:
        price = to_money(unit_price)
        off = to_money(discount)
        line_total(quantity, price, off)  # validates quantity and non-negative line
        qty = quantity if isinstance(quantity, Decimal) else Decimal(str(quantity))
        subtotal += (qty * price).quantize(CENT, rounding=ROUND_HALF_UP)
        discount_total += off
    total = subtotal - discount_total
    return SaleTotals(subtotal, discount_total, total)


def sum_money(amounts: Iterable[object]) -> Decimal:
    total = ZERO
    for amount in amounts:
        total += to_money(amount)
    return total


def balance_due(total_amount: object, paid: object) -> Decimal:
    """Amount still owed on a sale. Never negative."""
    remaining = to_money(total_amount) - to_money(paid)
    return remaining if remaining > 0 else ZERO


def payment_status(total_amount: object, paid: object) -> PaymentStatus:
    """'paid' when paid >= total (or nothing is owed), 'unpaid' when nothing is paid, else 'partial'."""
    total = to_money(total_amount)
    received = to_money(paid)
    if total <= 0 or received >= total:
        return "paid"
    if received <= 0:
        return "unpaid"
    return "partial"
