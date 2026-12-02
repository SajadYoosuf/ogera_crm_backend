"""
Who may see and change a quotation.

RULES (spec §3 and §10):
    - admin and manager see and can act on any quote.
    - staff see and act on quotes where they are the creator OR the contact is assigned to them.
      - 'can_edit' additionally requires status == 'draft'.
    - A staff member who fails the access check gets 404 (not 403) so the quote's existence
      is not revealed, matching the pattern used by sales_access.py.

HOW TO USE
    ensure_can_view(employee, quote, db)    # single quote reads
    ensure_can_edit(employee, quote, db)    # PATCH (draft only)
    ensure_can_act(employee, quote, db)     # send / accept / reject / convert
    apply_quote_scope(stmt, employee)       # list queries (adds WHERE clauses)
"""

from fastapi import HTTPException
from sqlalchemy import false, or_, select
from sqlalchemy.orm import Session

from models.contact_assignment import ContactAssignment
from models.quotation import Quotation

HEAD_ROLES = frozenset({"admin", "manager"})


def _role_slug(employee) -> str | None:
    return getattr(employee, "_role_slug", None) or getattr(employee, "role_slug", None)


def is_quote_head(employee) -> bool:
    return _role_slug(employee) in HEAD_ROLES


def _is_assigned_to_contact(db: Session, contact_id: int, employee_id: int) -> bool:
    """True when this employee is the latest assigned owner of the contact."""
    # We check the contact.assigned_to column via a simple scalar query.
    from models.contact import Contact  # local import to avoid circular
    return db.scalar(
        select(Contact.id).where(
            Contact.id == contact_id,
            Contact.assigned_to == employee_id,
            Contact.deleted_at.is_(None),
        )
    ) is not None


def can_view(db: Session, employee, quote: Quotation) -> bool:
    if is_quote_head(employee):
        return True
    if quote.created_by == employee.id:
        return True
    return _is_assigned_to_contact(db, quote.contact_id, employee.id)


def can_edit(db: Session, employee, quote: Quotation) -> bool:
    """Edit requires draft status."""
    if quote.status != "draft":
        return False
    return can_view(db, employee, quote)


def can_act(db: Session, employee, quote: Quotation) -> bool:
    """Send / accept / reject / delete / convert."""
    return can_view(db, employee, quote)


def ensure_can_view(db: Session, employee, quote: Quotation) -> None:
    if can_view(db, employee, quote):
        return
    raise HTTPException(status_code=404, detail="Quotation not found")


def ensure_can_edit(db: Session, employee, quote: Quotation) -> None:
    if quote.status not in ("draft",):
        raise HTTPException(status_code=409, detail="Only draft quotes can be edited.")
    if can_view(db, employee, quote):
        return
    raise HTTPException(status_code=404, detail="Quotation not found")


def ensure_can_act(db: Session, employee, quote: Quotation) -> None:
    if can_view(db, employee, quote):
        return
    raise HTTPException(status_code=404, detail="Quotation not found")


def apply_quote_scope(stmt, employee, db: Session):
    """Add visibility WHERE clauses to a quote SELECT statement for non-head employees."""
    if is_quote_head(employee):
        return stmt
    # Staff see: quotes they created OR contacts assigned to them.
    # Import here to avoid top-level circular imports.
    from models.contact import Contact
    assigned_contact_ids = select(Contact.id).where(
        Contact.assigned_to == employee.id,
        Contact.deleted_at.is_(None),
    )
    return stmt.where(
        or_(
            Quotation.created_by == employee.id,
            Quotation.contact_id.in_(assigned_contact_ids),
        )
    )
