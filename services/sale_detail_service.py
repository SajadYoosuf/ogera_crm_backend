"""Sale detail and the changes made from it: read one sale, record a payment, move the order status, replace items.

RULES (sales spec BE-16 to BE-20)
- Who may see or change a sale: services/sales_access.py. Out of scope is a 404, never a 403.
- Order status moves forward one step at a time: placed -> confirmed -> delivered.
- Cancel: placed or confirmed only, admin and manager only, needs a reason, blocked once any payment exists.
- Items change only while the sale is placed or confirmed, and the new total may not drop below what is paid.
- A payment is more than zero and at most the balance due. Not on a cancelled sale, not when nothing is owed.
- Every change writes a record_logs row: entity 'sale' for status and items, entity 'sale_payment' for payments.
- Money is computed in services/money.py. Payment status is derived, never stored.

LOCKING
- The sale row is locked FOR UPDATE before a payment or status change reads the paid total, so two
  payments cannot both fit inside the same balance.
"""

import datetime

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from models import Employee
from models.branch import Branch
from models.contact import Contact
from models.record_log import RecordLog
from models.sale import Sale
from models.sale_item import SaleItem
from models.sale_payment import SalePayment
from schemas.sale import SaleItemsReplace, SalePaymentIn, SaleStatusChange
from services.money import balance_due, payment_status, sale_totals, sum_money, to_money
from services.record_log_service import add_log
from services.sale_create_service import SaleCreateError, _validate_items
from services.sales_access import ensure_can_edit_sale, ensure_can_view_sale, is_sales_head

# Forward moves only. A sale can skip nothing.
FORWARD_STATUS = {"placed": "confirmed", "confirmed": "delivered"}
ITEMS_EDITABLE = frozenset({"placed", "confirmed"})
CANCELLABLE = frozenset({"placed", "confirmed"})


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _load_sale(db: Session, employee: Employee, sale_id: int, *, lock: bool = False) -> Sale:
    stmt = select(Sale).where(Sale.id == sale_id)
    if lock:
        stmt = stmt.with_for_update()
    sale = db.scalar(stmt)
    if sale is None:
        raise HTTPException(status_code=404, detail="Sale not found")
    ensure_can_view_sale(employee, sale)
    return sale


def _paid_total(db: Session, sale_id: int):
    return sum_money(db.scalars(select(SalePayment.amount).where(SalePayment.sale_id == sale_id)).all())


def _names(db: Session, employee_ids) -> dict[int, str | None]:
    ids = {i for i in employee_ids if i is not None}
    if not ids:
        return {}
    return {e.id: e.name for e in db.scalars(select(Employee).where(Employee.id.in_(ids)))}


def _ref(employee_id: int | None, names: dict[int, str | None]) -> dict | None:
    if employee_id is None:
        return None
    return {"id": employee_id, "name": names.get(employee_id)}


def _payment_dict(payment: SalePayment, names: dict[int, str | None]) -> dict:
    return {
        "id": payment.id,
        "amount": f"{to_money(payment.amount):.2f}",
        "method": payment.method,
        "other_note": payment.other_note,
        "reference": payment.reference,
        "paid_at": payment.paid_at,
        "recorded_by": _ref(payment.recorded_by, names),
    }


def get_sale_detail(db: Session, employee: Employee, sale_id: int) -> dict:
    """The full sale for the detail page. Raises 404 when the sale is missing or outside the user's scope."""
    sale = _load_sale(db, employee, sale_id)
    branch = db.get(Branch, sale.branch_id)
    contact = db.get(Contact, sale.contact_id)
    payments = list(db.scalars(select(SalePayment).where(SalePayment.sale_id == sale.id).order_by(SalePayment.id)))
    items = list(db.scalars(select(SaleItem).where(SaleItem.sale_id == sale.id).order_by(SaleItem.id)))

    payment_ids = [p.id for p in payments]
    log_scope = [and_(RecordLog.entity_type == "sale", RecordLog.entity_id == sale.id)]
    if payment_ids:
        log_scope.append(and_(RecordLog.entity_type == "sale_payment", RecordLog.entity_id.in_(payment_ids)))
    logs = list(db.scalars(
        select(RecordLog).where(or_(*log_scope)).order_by(RecordLog.created_at.desc(), RecordLog.id.desc())
    ))

    names = _names(db, [sale.created_by, *(p.recorded_by for p in payments), *(l.actor_id for l in logs)])
    total = to_money(sale.total_amount)
    paid = _paid_total(db, sale.id)
    owed = balance_due(total, paid)
    paid_any = paid > 0

    return {
        "id": sale.id,
        "sale_no": sale.sale_no,
        "sold_at": sale.sold_at,
        "source": sale.source,
        "order_status": sale.order_status,
        "cancel_reason": sale.cancel_reason,
        "notes": sale.notes,
        "branch": {"id": branch.id, "name": branch.name} if branch else {"id": sale.branch_id, "name": None},
        "created_by": _ref(sale.created_by, names),
        "customer": {"id": contact.id, "name": contact.name, "phone": contact.phone},
        "items": [
            {
                "id": i.id,
                "product_id": i.product_id,
                "product_name": i.product_name,
                "quantity": format(to_money(i.quantity), "f"),
                "unit_price": f"{to_money(i.unit_price):.2f}",
                "discount": f"{to_money(i.discount):.2f}",
                "line_total": f"{to_money(i.line_total):.2f}",
            }
            for i in items
        ],
        "subtotal": f"{to_money(sale.subtotal):.2f}",
        "discount_total": f"{to_money(sale.discount_total):.2f}",
        "total_amount": f"{total:.2f}",
        "paid_amount": f"{paid:.2f}",
        "balance_due": f"{owed:.2f}",
        "payment_status": payment_status(total, paid),
        "payments": [_payment_dict(p, names) for p in payments],
        "history": [
            {
                "id": l.id,
                "entity_type": l.entity_type,
                "action": l.action,
                "actor": _ref(l.actor_id, names),
                "old_value": l.old_value,
                "new_value": l.new_value,
                "created_at": l.created_at,
            }
            for l in logs
        ],
        "actions": {
            "can_record_payment": sale.order_status != "cancelled" and owed > 0,
            "can_cancel": is_sales_head(employee) and sale.order_status in CANCELLABLE and not paid_any,
            "can_edit_items": sale.order_status in ITEMS_EDITABLE,
            "next_statuses": [FORWARD_STATUS[sale.order_status]] if sale.order_status in FORWARD_STATUS else [],
        },
    }


def record_payment(db: Session, employee: Employee, sale_id: int, body: SalePaymentIn) -> None:
    """BE-17. Caller commits. Raises HTTPException 404/422 on rule failures."""
    sale = _load_sale(db, employee, sale_id, lock=True)
    if sale.order_status == "cancelled":
        raise HTTPException(status_code=422, detail="This sale is cancelled, so no payment can be recorded.")

    owed = balance_due(sale.total_amount, _paid_total(db, sale.id))
    if owed <= 0:
        raise HTTPException(status_code=422, detail="Nothing is owed on this sale.")

    amount = to_money(body.amount)
    if amount > owed:
        raise HTTPException(status_code=422, detail=f"The amount is more than the balance due ({owed:.2f}).")

    note = (body.other_note or "").strip() or None
    if body.method == "other" and not note:
        raise HTTPException(status_code=422, detail="Say what the 'other' payment was.")

    payment = SalePayment(
        sale_id=sale.id,
        amount=amount,
        method=body.method,
        other_note=note if body.method == "other" else None,
        reference=(body.reference or "").strip() or None,
        paid_at=_now(),
        recorded_by=employee.id,
    )
    db.add(payment)
    db.flush()
    add_log(db, "sale_payment", payment.id, "created", employee.id, None, f"{amount:.2f}")


def change_status(db: Session, employee: Employee, sale_id: int, body: SaleStatusChange) -> None:
    """BE-18 and BE-19. Caller commits."""
    sale = _load_sale(db, employee, sale_id, lock=True)
    old, new = sale.order_status, body.order_status

    if old in ("delivered", "cancelled"):
        raise HTTPException(status_code=422, detail=f"A {old} sale cannot change status.")
    if new == old:
        raise HTTPException(status_code=422, detail=f"The sale is already {old}.")

    if new == "cancelled":
        if not is_sales_head(employee):
            raise HTTPException(status_code=403, detail="Only a manager or admin can cancel a sale.")
        reason = (body.cancel_reason or "").strip()
        if not reason:
            raise HTTPException(status_code=422, detail="Give a reason for cancelling this sale.")
        if _paid_total(db, sale.id) > 0:
            raise HTTPException(status_code=422, detail="A sale with payments cannot be cancelled.")
        sale.cancel_reason = reason
    elif FORWARD_STATUS.get(old) != new:
        raise HTTPException(status_code=422, detail=f"A {old} sale can only move to {FORWARD_STATUS[old]}.")

    sale.order_status = new
    sale.updated_at = _now()
    add_log(db, "sale", sale.id, "status_changed", employee.id, old, new)


def replace_items(db: Session, employee: Employee, sale_id: int, body: SaleItemsReplace) -> None:
    """BE-20. Replaces every line, recomputes the totals, logs the change. Caller commits."""
    sale = _load_sale(db, employee, sale_id, lock=True)
    if sale.order_status not in ITEMS_EDITABLE:
        raise HTTPException(status_code=422, detail="Items can only be changed while the sale is placed or confirmed.")

    try:
        lines = _validate_items(db, body.items)  # same rules as create
        totals = sale_totals((l["quantity"], l["unit_price"], l["discount"]) for l in lines)
    except SaleCreateError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    paid = _paid_total(db, sale.id)
    if totals.total_amount < paid:
        raise HTTPException(
            status_code=422,
            detail=f"The new total ({totals.total_amount:.2f}) is less than the {paid:.2f} already paid.",
        )

    old_total = to_money(sale.total_amount)
    db.query(SaleItem).filter(SaleItem.sale_id == sale.id).delete(synchronize_session=False)
    for line in lines:
        fields = {k: v for k, v in line.items() if k != "override_note"}
        db.add(SaleItem(sale_id=sale.id, **fields))

    sale.subtotal = totals.subtotal
    sale.discount_total = totals.discount_total
    sale.total_amount = totals.total_amount
    override_notes = [l["override_note"] for l in lines if l["override_note"]]
    if override_notes:
        sale.notes = "\n".join(p for p in [(sale.notes or "").strip(), *override_notes] if p)
    sale.updated_at = _now()
    add_log(db, "sale", sale.id, "items_changed", employee.id, f"{old_total:.2f}", f"{totals.total_amount:.2f}")
