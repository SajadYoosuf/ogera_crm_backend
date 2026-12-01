"""Customer lookup and resolution for the new-sale form.

WHAT THIS DOES
    lookup_customer()   read-only: what does this phone number belong to? (GET /sales/customer-lookup)
    resolve_customer()  write: attach the sale to a live contact, convert an open lead, create a new
                        consumer contact, or refuse because the customer is deleted.

RULES
    - A phone number is matched on phone_key (last 10 digits), so "+91 90000 00003" and "9000000003"
      are the same customer.
    - Priority when a number matches more than one thing: live contact > open lead > deleted contact.
      A live contact always wins, even if an open lead also has the number.
    - Open lead = not converted, not lost, not deleted.
    - Deleted contact: staff are blocked. Admin and manager must restore the customer first
      (POST /sales/customers/{id}/restore). Nothing is created for a deleted match.
    - resolve_customer() does NOT commit. The caller (services/sale_create_service.py) commits once,
      so the customer, the lead conversion and the sale are one transaction.
    - A phone conflict raises 409 so the form can re-run the lookup and show the customer card.
"""

import datetime
from decimal import Decimal
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import Employee
from models.branch import Branch
from models.contact import Contact
from models.lead import Lead
from models.sale import Sale
from models.sale_payment import SalePayment
from phone_utils import clean_phone, phone_key
from services.lead_access import ensure_can_work_lead
from services.money import balance_due
from services.record_log_service import add_log
from services.sales_access import is_sales_head

LookupStatus = Literal["none", "contact", "lead", "deleted_contact"]
CLOSED_LEAD_STATUSES = ("converted", "lost")

RESTORE_MESSAGE_STAFF = "A manager must restore this customer."
RESTORE_MESSAGE_HEAD = "Restore this customer before creating a sale."


def normalise_phone_key(raw_phone: str) -> str:
    """Validate and reduce a typed phone to its 10-digit key. Raises ValueError for junk input."""
    return phone_key(clean_phone(raw_phone))


# ── lookups ──────────────────────────────────────────────────────────────────

def _live_contact(db: Session, key: str) -> Contact | None:
    return db.scalar(
        select(Contact)
        .where(Contact.phone_key == key, Contact.deleted_at.is_(None))
        .order_by(Contact.id)
        .limit(1)
    )


def _open_lead(db: Session, key: str) -> Lead | None:
    return db.scalar(
        select(Lead)
        .where(
            Lead.phone_key == key,
            Lead.deleted_at.is_(None),
            Lead.status.notin_(CLOSED_LEAD_STATUSES),
        )
        .order_by(Lead.id.desc())
        .limit(1)
    )


def _deleted_contact(db: Session, key: str) -> Contact | None:
    return db.scalar(
        select(Contact)
        .where(Contact.phone_key == key, Contact.deleted_at.is_not(None))
        .order_by(Contact.deleted_at.desc(), Contact.id.desc())
        .limit(1)
    )


def _branch_name(db: Session, branch_id: int | None) -> str | None:
    if branch_id is None:
        return None
    return db.scalar(select(Branch.name).where(Branch.id == branch_id))


def _employee_name(db: Session, employee_id: int | None) -> str | None:
    if employee_id is None:
        return None
    return db.scalar(select(Employee.name).where(Employee.id == employee_id))


def _contact_summary(db: Session, contact: Contact) -> dict:
    """Customer card: name, branch, owner, last purchase and money still owed (across open sales)."""
    sales = db.execute(
        select(Sale.id, Sale.total_amount, Sale.sold_at)
        .where(Sale.contact_id == contact.id, Sale.order_status != "cancelled")
    ).all()
    last_purchase = max((row.sold_at for row in sales), default=None)
    open_balance = Decimal("0.00")
    if sales:
        paid_rows = db.execute(
            select(SalePayment.sale_id, func.sum(SalePayment.amount))
            .where(SalePayment.sale_id.in_([row.id for row in sales]))
            .group_by(SalePayment.sale_id)
        ).all()
        paid_by_sale = {sale_id: total for sale_id, total in paid_rows}
        for row in sales:
            open_balance += balance_due(row.total_amount, paid_by_sale.get(row.id, 0))
    return {
        "id": contact.id,
        "name": contact.name,
        "phone": contact.phone,
        "branch": {"id": contact.branch_id, "name": _branch_name(db, contact.branch_id)} if contact.branch_id else None,
        "owner": {"id": contact.assigned_to, "name": _employee_name(db, contact.assigned_to)} if contact.assigned_to else None,
        "last_purchase_at": last_purchase,
        "open_balance": f"{open_balance:.2f}",
    }


def lookup_customer(db: Session, raw_phone: str) -> dict:
    """What does this phone number belong to? Read-only. Raises ValueError for a bad phone."""
    key = normalise_phone_key(raw_phone)

    contact = _live_contact(db, key)
    if contact is not None:
        return {"status": "contact", "contact": _contact_summary(db, contact)}

    lead = _open_lead(db, key)
    if lead is not None:
        name = " ".join(p for p in [lead.first_name, lead.last_name] if p).strip() or None
        return {
            "status": "lead",
            "lead": {
                "id": lead.id,
                "name": name,
                "phone": lead.phone or "",
                "status": lead.status,
                "branch": {"id": lead.branch_id, "name": _branch_name(db, lead.branch_id)} if lead.branch_id else None,
                "owner": {"id": lead.assigned_to, "name": _employee_name(db, lead.assigned_to)} if lead.assigned_to else None,
            },
        }

    deleted = _deleted_contact(db, key)
    if deleted is not None:
        return {
            "status": "deleted_contact",
            "contact": {"id": deleted.id, "name": deleted.name, "phone": deleted.phone},
        }

    return {"status": "none"}


# ── resolution (writes; caller commits) ──────────────────────────────────────

def resolve_customer(
    db: Session,
    employee: Employee,
    *,
    raw_phone: str,
    name: str | None,
    contact_id: int | None,
    lead_id: int | None,
    branch_id: int,
) -> tuple[Contact, Literal["contact", "lead", "new"], int | None]:
    """
    Return (contact, how it was matched, converted lead id or None). Adds rows to the session but does not commit.

    Raises:
      409 if the phone belongs to a different customer than contact_id/lead_id names,
          or if the number belongs to a deleted customer,
      403 if the open lead is not one this employee may work on,
      422 if a new customer is needed and no name was given.
    """
    key = normalise_phone_key(raw_phone)
    head = is_sales_head(employee)

    live = _live_contact(db, key)
    if live is not None:
        if contact_id is not None and contact_id != live.id:
            raise HTTPException(status_code=409, detail="This phone number belongs to another customer.")
        if lead_id is not None:
            lead = db.get(Lead, lead_id)
            if lead is None or lead.phone_key != key:
                raise HTTPException(status_code=409, detail="This phone number belongs to another customer.")
        return live, "contact", None

    lead = _open_lead(db, key)
    if lead is not None:
        if lead_id is not None and lead_id != lead.id:
            raise HTTPException(status_code=409, detail="This phone number belongs to another lead.")
        ensure_can_work_lead(employee, lead)
        # Imported here: lead_service pulls in a large graph and this module is loaded by the sales route.
        from services.lead_service import convert_lead

        result = convert_lead(db, lead.id, employee.id)  # flushes only; we commit later
        contact = db.get(Contact, result["contact_id"])
        if contact.branch_id is None:
            contact.branch_id = branch_id
        return contact, "lead", lead.id

    deleted = _deleted_contact(db, key)
    if deleted is not None:
        raise HTTPException(
            status_code=409,
            detail=RESTORE_MESSAGE_HEAD if head else RESTORE_MESSAGE_STAFF,
        )

    # No match: create a consumer contact owned by the seller, in the sale's branch.
    clean_name = (name or "").strip()
    if not clean_name:
        raise HTTPException(status_code=422, detail="Enter the customer's name for a new customer.")
    clean = clean_phone(raw_phone)
    contact = Contact(
        name=clean_name,
        phone=clean,
        phone_key=phone_key(clean),
        contact_type="consumer",
        assigned_to=employee.id,
        created_by=employee.id,
        branch_id=branch_id,
    )
    # A savepoint lets us recover from a concurrent create (migration 004b's unique index).
    try:
        with db.begin_nested():
            db.add(contact)
            db.flush()
        return contact, "new", None
    except IntegrityError:
        # Someone else created this number a moment ago: continue as an existing-contact match (BE-15).
        existing = _live_contact(db, key)
        if existing is None:
            raise HTTPException(status_code=409, detail="This phone number belongs to another customer.")
        return existing, "contact", None


# ── restore ──────────────────────────────────────────────────────────────────

def restore_customer(db: Session, employee: Employee, contact_id: int) -> Contact:
    """Undo a soft delete. Heads only. Does not commit."""
    if not is_sales_head(employee):
        raise HTTPException(status_code=403, detail="Only a manager or admin can restore a customer.")
    contact = db.get(Contact, contact_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    if contact.deleted_at is None:
        raise HTTPException(status_code=409, detail="This customer is not deleted.")
    clash = db.scalar(
        select(Contact.id).where(
            Contact.phone_key == contact.phone_key,
            Contact.deleted_at.is_(None),
            Contact.id != contact.id,
        )
    )
    if clash is not None:
        raise HTTPException(status_code=409, detail=f"Another live customer already has this number (contact {clash}).")
    contact.deleted_at = None
    add_log(db, "contact", contact.id, "restored", employee.id)
    return contact
