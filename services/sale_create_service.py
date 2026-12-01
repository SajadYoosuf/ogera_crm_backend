"""Create a sale from the new-sale form (POST /sales).

ONE TRANSACTION
    resolve the customer (may convert a lead, may create a contact)
    -> allocate the sale number (sale_sequences row locked FOR UPDATE)
    -> insert sale, items, payments and a record_logs row
    -> commit once. Any failure rolls everything back.

IDEMPOTENCY
    A repeated idempotency_key returns the sale that already exists (replayed=True) instead of making
    a second one. If two requests race, the loser's unique-key error is caught and the winner's sale is
    returned.

VALIDATION (422 with one plain sentence unless noted)
    quantity > 0; unit price and discount >= 0; discount <= quantity * unit price;
    product must be active; a changed unit price needs a reason; each payment > 0; payments <= total;
    method 'other' needs a note; staff can only use their own branch; only managers and admins may
    backdate (sold_at).
"""

import datetime
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import Employee
from models.branch import Branch
from models.product import Product
from models.sale import Sale
from models.sale_item import SaleItem
from models.sale_payment import SalePayment
from models.sale_sequence import SaleSequence
from services.money import ZERO, line_total, payment_status, sale_totals, sum_money, to_money
from services.customer_resolution import resolve_customer
from services.record_log_service import add_log
from services.sale_pending_service import has_won_log
from services.sale_service import IST
from services.sales_access import ensure_can_view_sale, is_sales_head

PAYMENT_METHODS = frozenset({"cash", "upi", "card", "bank", "other"})


class SaleCreateError(Exception):
    """Raised inside create_sale for validation failures. Converted to HTTP 422 by the route."""


def _catalogue_price(product: Product) -> Decimal:
    return to_money(product.offer_price if product.offer_price is not None else product.price)


def _validate_items(db: Session, items: list) -> list[dict]:
    """Check each line and fill in the snapshot fields. Returns one dict per line."""
    prepared = []
    for index, item in enumerate(items, start=1):
        if item.quantity <= 0:
            raise SaleCreateError(f"Line {index}: quantity must be more than zero.")
        product = None
        if item.product_id is not None:
            product = db.get(Product, item.product_id)
            if product is None or not product.is_active:
                raise SaleCreateError(f"Line {index}: this product is not in the active catalogue.")
            name = product.name
            catalogue = _catalogue_price(product)
            if to_money(item.unit_price) != catalogue and not (item.price_override_reason or "").strip():
                raise SaleCreateError(f"Line {index}: give a reason for changing the price from {catalogue}.")
        else:
            name = (item.name or "").strip()
            if not name:
                raise SaleCreateError(f"Line {index}: enter the item name.")
        try:
            total = line_total(item.quantity, item.unit_price, item.discount)
        except ValueError as exc:
            raise SaleCreateError(f"Line {index}: {exc}.") from exc
        prepared.append({
            "product_id": product.id if product else None,
            "product_name": name[:120],
            "quantity": item.quantity,
            "unit_price": to_money(item.unit_price),
            "discount": to_money(item.discount),
            "line_total": total,
            "override_note": (
                f"{name}: price {to_money(item.unit_price)} instead of {_catalogue_price(product)} "
                f"({item.price_override_reason.strip()})"
                if product is not None and to_money(item.unit_price) != _catalogue_price(product)
                else None
            ),
        })
    return prepared


def _validate_payments(payments: list, total: Decimal) -> list[dict]:
    prepared = []
    for index, payment in enumerate(payments, start=1):
        amount = to_money(payment.amount)
        if amount <= 0:
            raise SaleCreateError(f"Payment {index}: the amount must be more than zero.")
        if payment.method not in PAYMENT_METHODS:
            raise SaleCreateError(f"Payment {index}: unknown payment method.")
        note = (payment.other_note or "").strip() or None
        if payment.method == "other" and not note:
            raise SaleCreateError(f"Payment {index}: say what the 'other' payment was.")
        prepared.append({
            "amount": amount,
            "method": payment.method,
            "other_note": note if payment.method == "other" else None,
            "reference": (payment.reference or "").strip() or None,
        })
    paid = sum_money(p["amount"] for p in prepared)
    if paid > total:
        raise SaleCreateError(f"Payments ({paid:.2f}) are more than the total ({total:.2f}).")
    return prepared


def _next_sale_no(db: Session, branch_id: int, year: int) -> str:
    """Allocate the next number for (branch, year). The row lock keeps numbers unique and gap-free."""
    row = db.scalar(
        select(SaleSequence)
        .where(SaleSequence.branch_id == branch_id, SaleSequence.year == year)
        .with_for_update()
    )
    if row is None:
        try:
            with db.begin_nested():
                db.add(SaleSequence(branch_id=branch_id, year=year, last_no=0))
                db.flush()
        except IntegrityError:
            pass  # another request created the row first; lock it below
        row = db.scalar(
            select(SaleSequence)
            .where(SaleSequence.branch_id == branch_id, SaleSequence.year == year)
            .with_for_update()
        )
    row.last_no += 1
    return f"{year}-B{branch_id:03d}-{row.last_no:05d}"


def _existing_by_key(db: Session, key: str | None) -> Sale | None:
    if not key:
        return None
    return db.scalar(select(Sale).where(Sale.idempotency_key == key))


def create_sale(db: Session, employee: Employee, body) -> tuple[Sale, str, bool]:
    """
    Create one sale. Returns (sale, customer_match, replayed).
    customer_match is "contact", "lead" or "new". replayed is True when the idempotency key was already used.
    Raises HTTPException (403/404/409/422) for rule failures. On any raise, the caller must roll back.
    """
    existing = _existing_by_key(db, body.idempotency_key)
    if existing is not None:
        ensure_can_view_sale(employee, existing)
        return existing, "contact", True

    head = is_sales_head(employee)
    if not head:
        if employee.branch_id is None:
            raise HTTPException(status_code=403, detail="Your account has no branch, so you cannot create sales.")
        if body.branch_id != employee.branch_id:
            raise HTTPException(status_code=403, detail="Staff can only create sales in their own branch.")
        if body.sold_at is not None:
            raise HTTPException(status_code=403, detail="Only a manager or admin can backdate a sale.")
    if db.get(Branch, body.branch_id) is None:
        raise HTTPException(status_code=422, detail="Branch not found.")

    now = datetime.datetime.now(datetime.timezone.utc)
    sold_at = body.sold_at or now
    if sold_at.tzinfo is None:
        sold_at = sold_at.replace(tzinfo=datetime.timezone.utc)

    # BE-25: a pipeline sale must come from a contact that has reached the Won stage.
    if body.source == "pipeline":
        if body.contact_id is None:
            raise HTTPException(status_code=422, detail="A pipeline sale needs the contact it is for.")
        if not has_won_log(db, body.contact_id):
            raise HTTPException(
                status_code=422,
                detail="This contact has not reached the Won stage, so a pipeline sale cannot be created.",
            )

    try:
        if not body.items:
            raise SaleCreateError("Add at least one item.")
        lines = _validate_items(db, body.items)
        totals = sale_totals((l["quantity"], l["unit_price"], l["discount"]) for l in lines)
        payments = _validate_payments(body.payments, totals.total_amount)
    except SaleCreateError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    contact, match, converted_lead_id = resolve_customer(
        db,
        employee,
        raw_phone=body.phone,
        name=body.name,
        contact_id=body.contact_id,
        lead_id=body.lead_id,
        branch_id=body.branch_id,
    )

    sale_no = _next_sale_no(db, body.branch_id, sold_at.astimezone(IST).year)
    notes_parts = [p for p in [(body.notes or "").strip(), *[l["override_note"] for l in lines if l["override_note"]]] if p]
    sale = Sale(
        sale_no=sale_no,
        contact_id=contact.id,
        lead_id=converted_lead_id,
        branch_id=body.branch_id,
        source=body.source,
        order_status="placed",
        subtotal=totals.subtotal,
        discount_total=totals.discount_total,
        total_amount=totals.total_amount,
        sold_at=sold_at,
        created_by=employee.id,
        created_at=now,
        notes="\n".join(notes_parts) or None,
        idempotency_key=body.idempotency_key,
    )
    db.add(sale)
    db.flush()

    for line in lines:
        fields = {k: v for k, v in line.items() if k != "override_note"}
        db.add(SaleItem(sale_id=sale.id, **fields))
    for payment in payments:
        db.add(SalePayment(sale_id=sale.id, paid_at=now, recorded_by=employee.id, **payment))
    add_log(db, "sale", sale.id, "created", employee.id, None, sale_no)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        # Concurrent duplicate: the same idempotency key won the race (BE-14/15). Return that sale.
        winner = _existing_by_key(db, body.idempotency_key)
        if winner is not None:
            return winner, "contact", True
        raise HTTPException(status_code=409, detail="Could not save the sale. Please try again.")

    return sale, match, False


def sale_money_summary(db: Session, sale: Sale) -> dict:
    paid = sum_money(db.scalars(select(SalePayment.amount).where(SalePayment.sale_id == sale.id)).all())
    return {
        "total_amount": f"{to_money(sale.total_amount):.2f}",
        "paid_amount": f"{paid:.2f}",
        "balance_due": f"{max(to_money(sale.total_amount) - paid, ZERO):.2f}",
        "payment_status": payment_status(sale.total_amount, paid),
    }
