"""Who may see and change a sale. One place for the sales role scope; every sales route uses it.

RULES
- admin and manager ("heads") see and change sales in any branch.
- every other role (staff) sees and changes only sales that are BOTH in their own branch
  AND created by them. Staff with no branch see nothing.
- a staff member asking for a sale outside their scope gets 404, not 403, so the sale's
  existence is not revealed.

HOW TO USE
    stmt = apply_sales_scope(select(Sale), employee)        # lists and counts
    ensure_can_view_sale(employee, sale)                     # single sale reads
    ensure_can_edit_sale(employee, sale)                     # sale writes
"""

from fastapi import HTTPException
from sqlalchemy import false
from sqlalchemy.sql import ColumnElement, Select

from models.sale import Sale

HEAD_ROLES = frozenset({"admin", "manager"})


def _role_slug(employee) -> str | None:
    # Set by auth.get_current_user; falls back to the plain attribute used by some test fixtures.
    return getattr(employee, "_role_slug", None) or getattr(employee, "role_slug", None)


def is_sales_head(employee) -> bool:
    return _role_slug(employee) in HEAD_ROLES


def scope_clauses(employee) -> list[ColumnElement]:
    """SQL conditions a sale must match to be visible to this employee. Empty list means no limit."""
    if is_sales_head(employee):
        return []
    branch_id = getattr(employee, "branch_id", None)
    if branch_id is None:
        return [false()]
    return [Sale.branch_id == branch_id, Sale.created_by == employee.id]


def apply_sales_scope(stmt: Select, employee) -> Select:
    for clause in scope_clauses(employee):
        stmt = stmt.where(clause)
    return stmt


def can_view_sale(employee, sale: Sale) -> bool:
    if is_sales_head(employee):
        return True
    branch_id = getattr(employee, "branch_id", None)
    return branch_id is not None and sale.branch_id == branch_id and sale.created_by == employee.id


def ensure_can_view_sale(employee, sale: Sale) -> None:
    if can_view_sale(employee, sale):
        return
    raise HTTPException(status_code=404, detail="Sale not found")


def ensure_can_edit_sale(employee, sale: Sale) -> None:
    # Same rule as viewing for now: staff can change only their own sales in their own branch.
    ensure_can_view_sale(employee, sale)
