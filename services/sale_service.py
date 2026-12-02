"""Sales register queries: one page of sales with payment totals, filters, search and sorting.

RULES
- Who may see which sale is decided by services/sales_access.py (apply_sales_scope). Every query here
  goes through it. Staff are limited to their own branch and their own sales; the branch filter is
  honoured only for admin and manager.
- Payment totals come from a LEFT JOIN on a SUM(amount) subquery over sale_payments. Payment status is
  derived from that sum (services/money.py rules), never stored.
- Totals and counts use the same filtered query, so `total` always matches the rows across all pages.
"""

import datetime
import re
from collections import defaultdict

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from models import Employee
from models.branch import Branch
from models.contact import Contact
from models.sale import Sale
from models.sale_item import SaleItem
from models.sale_payment import SalePayment
from schemas.sale import ContactSalesSummary, ContactSalesResponse
from services.money import balance_due, payment_status, to_money
from services.sales_access import apply_sales_scope, is_sales_head

# Business days are IST (UTC+05:30), the same as business_time.py's default for this company.
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
ITEMS_SUMMARY_NAMES = 2

# One row per sale: total of its payments. Sales with no payments are matched by the outer join.
_PAID_SUBQUERY = (
    select(SalePayment.sale_id.label("sale_id"), func.sum(SalePayment.amount).label("paid"))
    .group_by(SalePayment.sale_id)
    .subquery()
)
_PAID = func.coalesce(_PAID_SUBQUERY.c.paid, 0)
# Same rule as services/money.payment_status, written as SQL so the filter and the row agree.
_PAYMENT_STATUS_SQL = case(
    (or_(Sale.total_amount <= 0, _PAID >= Sale.total_amount), "paid"),
    (_PAID <= 0, "unpaid"),
    else_="partial",
)


def _joined(*columns):
    """SELECT <columns> FROM sales with the customer, branch, creator and payment-total joins."""
    return (
        select(*columns)
        .select_from(Sale)
        .join(Contact, Contact.id == Sale.contact_id)
        .join(Branch, Branch.id == Sale.branch_id)
        .join(Employee, Employee.id == Sale.created_by)
        .outerjoin(_PAID_SUBQUERY, _PAID_SUBQUERY.c.sale_id == Sale.id)
    )


def _filter_conditions(
    employee: Employee,
    *,
    branch_id: int | None,
    order_status: str | None,
    payment_status_filter: str | None,
    source: str | None,
    date_from: datetime.date | None,
    date_to: datetime.date | None,
    q: str | None,
) -> list:
    conditions = []
    if branch_id is not None and is_sales_head(employee):
        conditions.append(Sale.branch_id == branch_id)
    if order_status:
        conditions.append(Sale.order_status == order_status)
    if source:
        conditions.append(Sale.source == source)
    if payment_status_filter:
        conditions.append(_PAYMENT_STATUS_SQL == payment_status_filter)
    if date_from:
        conditions.append(Sale.sold_at >= datetime.datetime.combine(date_from, datetime.time.min, tzinfo=IST))
    if date_to:
        next_day = date_to + datetime.timedelta(days=1)
        conditions.append(Sale.sold_at < datetime.datetime.combine(next_day, datetime.time.min, tzinfo=IST))
    term = (q or "").strip()
    if term:
        match = [
            Sale.sale_no.icontains(term, autoescape=True),
            Contact.name.icontains(term, autoescape=True),
            Contact.phone.icontains(term, autoescape=True),
        ]
        digits = re.sub(r"\D", "", term)
        # Only a term that looks like a phone number (digits, spaces, +, -, brackets) is matched on
        # phone_key. Otherwise "P-001" would match every number that contains "001".
        if len(digits) >= 3 and re.fullmatch(r"[\d\s+()-]+", term):
            # phone_key holds the last 10 digits, so a partial number still matches.
            match.append(Contact.phone_key.contains(digits, autoescape=True))
        conditions.append(or_(*match))
    return conditions


def _items_summaries(db: Session, sale_ids: list[int]) -> dict[int, tuple[str, int]]:
    """For each sale: ("Name ×qty, Name ×qty +N more", line count). One query for the whole page."""
    if not sale_ids:
        return {}
    lines = defaultdict(list)
    for item in db.scalars(
        select(SaleItem).where(SaleItem.sale_id.in_(sale_ids)).order_by(SaleItem.sale_id, SaleItem.id)
    ):
        lines[item.sale_id].append(item)

    summaries: dict[int, tuple[str, int]] = {}
    for sale_id, items in lines.items():
        shown = [f"{item.product_name} ×{_qty(item.quantity)}" for item in items[:ITEMS_SUMMARY_NAMES]]
        extra = len(items) - ITEMS_SUMMARY_NAMES
        text = ", ".join(shown) + (f" +{extra} more" if extra > 0 else "")
        summaries[sale_id] = (text, len(items))
    return summaries


def _qty(value) -> str:
    text = format(to_money(value), "f")
    return text[:-3] if text.endswith(".00") else text


def list_sales(
    db: Session,
    employee: Employee,
    *,
    branch_id: int | None,
    order_status: str | None,
    payment_status_filter: str | None,
    source: str | None,
    date_from: datetime.date | None,
    date_to: datetime.date | None,
    q: str | None,
    sort_by: str,
    sort_dir: str,
    page: int,
    limit: int,
) -> tuple[list[dict], int]:
    """Return (rows for this page, total matching rows). Each row is a plain dict ready for SaleListItem."""
    conditions = _filter_conditions(
        employee,
        branch_id=branch_id,
        order_status=order_status,
        payment_status_filter=payment_status_filter,
        source=source,
        date_from=date_from,
        date_to=date_to,
        q=q,
    )

    filtered = apply_sales_scope(_joined(Sale.id).where(*conditions), employee)
    total = db.scalar(select(func.count()).select_from(filtered.subquery())) or 0

    sort_column = Sale.total_amount if sort_by == "total_amount" else Sale.sold_at
    descending = sort_dir == "desc"
    order_by = (
        (sort_column.desc(), Sale.id.desc()) if descending else (sort_column.asc(), Sale.id.asc())
    )

    page_stmt = apply_sales_scope(
        _joined(
            Sale,
            Contact.id, Contact.name, Contact.phone,
            Branch.id, Branch.name,
            Employee.id, Employee.name,
            _PAID.label("paid"),
        ).where(*conditions),
        employee,
    )
    rows = db.execute(
        page_stmt.order_by(*order_by).offset((page - 1) * limit).limit(limit)
    ).all()

    summaries = _items_summaries(db, [row[0].id for row in rows])
    out: list[dict] = []
    for sale, contact_id, contact_name, contact_phone, branch_row_id, branch_name, creator_id, creator_name, paid in rows:
        total_amount = to_money(sale.total_amount)
        paid_amount = to_money(paid)
        summary_text, item_count = summaries.get(sale.id, ("", 0))
        out.append({
            "id": sale.id,
            "sale_no": sale.sale_no,
            "sold_at": sale.sold_at,
            "source": sale.source,
            "order_status": sale.order_status,
            "customer": {"id": contact_id, "name": contact_name, "phone": contact_phone},
            "branch": {"id": branch_row_id, "name": branch_name},
            "created_by": {"id": creator_id, "name": creator_name},
            "items_summary": summary_text,
            "item_count": item_count,
            "total_amount": str(total_amount),
            "paid_amount": str(paid_amount),
            "balance_due": str(balance_due(total_amount, paid_amount)),
            "payment_status": payment_status(total_amount, paid_amount),
            "cancel_reason": sale.cancel_reason,
        })
    return out, total


def list_sales_for_contact(db: Session, contact_id: int) -> ContactSalesResponse:
    """Return all sales for a contact (up to 50, newest first) plus a summary.

    Contact access must be enforced by the caller before invoking this.
    """
    # Aggregate summary: count, lifetime value, and outstanding balance (never negative).
    outstanding_expr = func.sum(
        case(
            (Sale.total_amount > _PAID, Sale.total_amount - _PAID),
            else_=0,
        )
    )
    agg = db.execute(
        _joined(
            func.count(Sale.id).label("cnt"),
            func.coalesce(func.sum(Sale.total_amount), 0).label("lifetime"),
            func.coalesce(outstanding_expr, 0).label("outstanding"),
        ).where(Sale.contact_id == contact_id)
    ).one()

    summary = ContactSalesSummary(
        total_count=agg.cnt,
        lifetime_value=str(to_money(agg.lifetime)),
        outstanding_balance=str(to_money(agg.outstanding)),
    )

    rows = db.execute(
        _joined(
            Sale,
            Contact.id, Contact.name, Contact.phone,
            Branch.id, Branch.name,
            Employee.id, Employee.name,
            _PAID.label("paid"),
        ).where(Sale.contact_id == contact_id)
        .order_by(Sale.sold_at.desc(), Sale.id.desc())
        .limit(50)
    ).all()

    summaries = _items_summaries(db, [row[0].id for row in rows])
    items = []
    for sale, c_id, c_name, c_phone, b_id, b_name, e_id, e_name, paid in rows:
        total_amount = to_money(sale.total_amount)
        paid_amount = to_money(paid)
        summary_text, item_count = summaries.get(sale.id, ("", 0))
        items.append({
            "id": sale.id,
            "sale_no": sale.sale_no,
            "sold_at": sale.sold_at,
            "source": sale.source,
            "order_status": sale.order_status,
            "customer": {"id": c_id, "name": c_name, "phone": c_phone},
            "branch": {"id": b_id, "name": b_name},
            "created_by": {"id": e_id, "name": e_name},
            "items_summary": summary_text,
            "item_count": item_count,
            "total_amount": str(total_amount),
            "paid_amount": str(paid_amount),
            "balance_due": str(balance_due(total_amount, paid_amount)),
            "payment_status": payment_status(total_amount, paid_amount),
            "cancel_reason": sale.cancel_reason,
        })

    return ContactSalesResponse(summary=summary, items=items)
