"""
Branch routes — the company's office branches, stored in the `branches` table of its own schema.

The frontend calls the list to fill branch dropdowns. Admin and manager add, rename and turn
branches off in Settings → Branches. Every query runs in the caller's tenant schema
(get_tenant_db), so one company never reads another company's branches.

ROUTE OVERVIEW:
    GET    /branches           — active branches (dropdowns; any signed-in employee)
    GET    /branches/all       — every branch, including inactive (admin and manager)
    GET    /branches/{id}      — one active branch by id
    POST   /branches           — add a branch (admin and manager)
    PATCH  /branches/{id}      — rename or turn on/off (admin and manager)
    DELETE /branches/{id}      — delete a branch no employee or contact uses (admin and manager)
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import settings_catalog as catalog
from auth import get_current_user, get_tenant_db, require_admin_or_manager
from models import Contact, Employee
from models.branch import Branch
from schemas.branch import BranchCreate, BranchResponse, BranchUpdate

router = APIRouter(
    prefix="/branches",
    tags=["branches"],
    dependencies=[Depends(get_current_user)],
)

DUPLICATE_BRANCH = "A branch with this name already exists"


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=DUPLICATE_BRANCH)


def _row_or_404(db: Session, branch_id: int) -> Branch:
    row = db.get(Branch, branch_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Branch not found")
    return row


@router.get("", response_model=list[BranchResponse], summary="List active branches")
def list_branches(
    db: Session = Depends(get_tenant_db),
    _: Employee = Depends(get_current_user),
):
    """Active branches in name order. The contact and employee forms use this for their Branch dropdown."""
    return db.query(Branch).filter(Branch.is_active.is_(True)).order_by(Branch.name).all()


@router.get("/all", response_model=list[BranchResponse], summary="All branches (admin and manager)")
def list_all_branches(
    db: Session = Depends(get_tenant_db),
    _: Employee = Depends(require_admin_or_manager),
):
    """Every branch, including the turned-off ones, for the Settings screen."""
    return db.query(Branch).order_by(Branch.is_active.desc(), Branch.name).all()


@router.get("/{branch_id}", response_model=BranchResponse, summary="Get a single branch")
def get_branch(
    branch_id: int,
    db: Session = Depends(get_tenant_db),
    _: Employee = Depends(get_current_user),
):
    """One active branch by id. 404 if it does not exist or is turned off."""
    row = db.query(Branch).filter(Branch.id == branch_id, Branch.is_active.is_(True)).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Branch not found")
    return row


@router.post("", response_model=BranchResponse, status_code=201, summary="Add a branch")
def create_branch(
    body: BranchCreate,
    db: Session = Depends(get_tenant_db),
    _: Employee = Depends(require_admin_or_manager),
):
    """Adds a branch. The code is made from the name (e.g. "Kochi Office" -> "kochi_office") and never changes."""
    code = catalog.slugify(body.name, 30)
    if db.query(Branch.id).filter((Branch.code == code) | (func.lower(Branch.name) == body.name.lower())).first():
        raise HTTPException(status_code=409, detail=DUPLICATE_BRANCH)
    row = Branch(name=body.name, code=code, is_active=True)
    db.add(row)
    _commit(db)
    db.refresh(row)
    return row


@router.patch("/{branch_id}", response_model=BranchResponse, summary="Rename or turn a branch on or off")
def update_branch(
    branch_id: int,
    body: BranchUpdate,
    db: Session = Depends(get_tenant_db),
    _: Employee = Depends(require_admin_or_manager),
):
    """Changes the name or the active flag. The code stays the same, because records refer to it."""
    row = _row_or_404(db, branch_id)
    data = body.model_dump(exclude_unset=True)
    if "name" in data:
        taken = (
            db.query(Branch.id)
            .filter(func.lower(Branch.name) == data["name"].lower(), Branch.id != branch_id)
            .first()
        )
        if taken:
            raise HTTPException(status_code=409, detail=DUPLICATE_BRANCH)
        row.name = data["name"]
    if "is_active" in data:
        row.is_active = bool(data["is_active"])
    _commit(db)
    db.refresh(row)
    return row


@router.delete("/{branch_id}", status_code=204, summary="Delete a branch no one uses")
def delete_branch(
    branch_id: int,
    db: Session = Depends(get_tenant_db),
    _: Employee = Depends(require_admin_or_manager),
):
    """Deletes a branch. 409 while any employee or contact still points at it: turn it off instead."""
    row = _row_or_404(db, branch_id)
    employees = db.query(func.count(Employee.id)).filter(Employee.branch_id == branch_id).scalar() or 0
    contacts = db.query(func.count(Contact.id)).filter(Contact.branch_id == branch_id).scalar() or 0
    if employees or contacts:
        raise HTTPException(
            status_code=409,
            detail=f"Branch is used by {employees} employee(s) and {contacts} contact(s). Turn it off instead",
        )
    db.delete(row)
    db.commit()
