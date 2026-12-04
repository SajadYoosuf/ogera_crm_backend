"""
Expenses router — field-staff expense claim review.

ROUTE OVERVIEW:
    POST /expenses              — employee submits a new claim (any auth user)
    GET  /expenses              — list claims; heads see all, staff see own only
    GET  /expenses/{id}         — single claim detail; staff may only fetch their own
    POST /expenses/{id}/approve — manager/admin approves a pending claim
    POST /expenses/{id}/reject  — manager/admin rejects a pending claim with a note

AUTH:
    All endpoints require a valid JWT (router-level).
    Approve and reject additionally require admin or manager role.
    Staff employees can create claims and read back their own; they cannot see others'.

BUSINESS RULES:
    - Only pending claims can be approved or rejected (409 otherwise).
    - A rejection note is required; it is stored and surfaced to the employee.
    - reviewed_by and reviewed_at are set on approve and reject.
"""

import datetime
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from auth import HEAD_OFFICE_ROLES, get_current_user, get_tenant_db
from models.employee import Employee
from models.expense import Expense
from schemas.expense import ExpenseCreate, ExpenseListResponse, ExpenseRejectRequest, ExpenseResponse

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/expenses",
    tags=["expenses"],
    dependencies=[Depends(get_current_user)],
)

VALID_CATEGORIES = {"petrol", "food", "maintenance", "accommodation", "other"}


# ── Helpers ────────────────────────────────────────────────────────────────────

def _enrich(expense: Expense) -> ExpenseResponse:
    return ExpenseResponse(
        id=expense.id,
        employee_id=expense.employee_id,
        employee_name=expense.employee.name if expense.employee else None,
        title=expense.title,
        category=expense.category,
        amount=float(expense.amount),
        bill_photo_url=expense.bill_photo_url,
        status=expense.status,
        rejection_reason=expense.rejection_reason,
        reviewed_by=expense.reviewed_by,
        reviewed_by_name=expense.reviewer.name if expense.reviewer else None,
        reviewed_at=expense.reviewed_at,
        created_at=expense.created_at,
    )


def _get_or_404(expense_id: int, db: Session) -> Expense:
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(status_code=404, detail="Expense claim not found.")
    return expense


def _assert_pending(expense: Expense) -> None:
    if expense.status != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"This claim is already {expense.status} and cannot be updated.",
        )


def _is_head(user: Employee) -> bool:
    return getattr(user, "_role_slug", None) in HEAD_OFFICE_ROLES


# ── Create ─────────────────────────────────────────────────────────────────────

@router.post("", response_model=ExpenseResponse, status_code=201, summary="Submit an expense claim")
def create_expense(
    body: ExpenseCreate,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    if body.category not in VALID_CATEGORIES:
        raise HTTPException(status_code=422, detail=f"Category must be one of: {', '.join(sorted(VALID_CATEGORIES))}.")

    expense = Expense(
        employee_id=current_user.id,
        title=body.title.strip(),
        category=body.category,
        amount=body.amount,
        bill_photo_url=body.bill_photo_url,
        status="pending",
    )
    db.add(expense)
    db.commit()
    db.refresh(expense)
    return _enrich(expense)


# ── List ───────────────────────────────────────────────────────────────────────

@router.get("", response_model=ExpenseListResponse, summary="List expense claims")
def list_expenses(
    status: str | None = Query(None, description="Filter: pending|approved|rejected"),
    employee_id: int | None = Query(None, description="Filter by employee id (heads only)"),
    date_from: datetime.date | None = Query(None, description="Inclusive start date, YYYY-MM-DD"),
    date_to: datetime.date | None = Query(None, description="Inclusive end date, YYYY-MM-DD"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    base = select(Expense)

    # Staff can only see their own claims regardless of any filter sent.
    if not _is_head(current_user):
        base = base.where(Expense.employee_id == current_user.id)
    elif employee_id is not None:
        base = base.where(Expense.employee_id == employee_id)

    if status:
        base = base.where(Expense.status == status)
    if date_from:
        base = base.where(Expense.created_at >= datetime.datetime.combine(date_from, datetime.time.min))
    if date_to:
        base = base.where(Expense.created_at < datetime.datetime.combine(date_to + datetime.timedelta(days=1), datetime.time.min))

    base = base.order_by(Expense.created_at.desc())

    total = db.execute(select(func.count()).select_from(base.subquery())).scalar_one()
    rows = db.execute(base.offset(skip).limit(limit)).scalars().all()

    # pending_count: for heads, all pending in the tenant; for staff, their own pending.
    pending_q = select(func.count()).where(Expense.status == "pending")
    if not _is_head(current_user):
        pending_q = pending_q.where(Expense.employee_id == current_user.id)
    pending_count = db.execute(pending_q).scalar_one()

    return ExpenseListResponse(
        items=[_enrich(e) for e in rows],
        total=total,
        pending_count=pending_count,
    )


# ── Detail ─────────────────────────────────────────────────────────────────────

@router.get("/{expense_id}", response_model=ExpenseResponse, summary="Get expense claim detail")
def get_expense(
    expense_id: int,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    expense = _get_or_404(expense_id, db)
    if not _is_head(current_user) and expense.employee_id != current_user.id:
        raise HTTPException(status_code=403, detail="You can only view your own expense claims.")
    return _enrich(expense)


# ── Approve ────────────────────────────────────────────────────────────────────

@router.post("/{expense_id}/approve", response_model=ExpenseResponse, summary="Approve an expense claim")
def approve_expense(
    expense_id: int,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    if not _is_head(current_user):
        raise HTTPException(status_code=403, detail="Only managers and admins can approve expense claims.")

    expense = _get_or_404(expense_id, db)
    _assert_pending(expense)

    expense.status = "approved"
    expense.reviewed_by = current_user.id
    expense.reviewed_at = datetime.datetime.now(datetime.timezone.utc)

    db.commit()
    db.refresh(expense)
    return _enrich(expense)


# ── Reject ─────────────────────────────────────────────────────────────────────

@router.post("/{expense_id}/reject", response_model=ExpenseResponse, summary="Reject an expense claim")
def reject_expense(
    expense_id: int,
    body: ExpenseRejectRequest,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    if not _is_head(current_user):
        raise HTTPException(status_code=403, detail="Only managers and admins can reject expense claims.")

    expense = _get_or_404(expense_id, db)
    _assert_pending(expense)

    expense.status = "rejected"
    expense.rejection_reason = body.rejection_reason
    expense.reviewed_by = current_user.id
    expense.reviewed_at = datetime.datetime.now(datetime.timezone.utc)

    db.commit()
    db.refresh(expense)
    return _enrich(expense)
