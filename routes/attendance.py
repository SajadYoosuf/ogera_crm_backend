"""
Attendance routes — daily field check-in / check-out.

WHAT THIS FILE DOES:
    POST /attendance/checkin   — start today's field session (GPS point recorded)
    POST /attendance/checkout  — end today's field session
    GET  /attendance/today     — return today's attendance record (or null if not checked in)

WHO CAN USE IT:
    Any active signed-in employee. Admin and manager may check in, but in practice
    only field staff use this from the mobile app.

BUSINESS RULES:
    - One session per employee per IST calendar day. A second check-in returns 409.
    - Checkout is only allowed when an open session exists for today.
    - GPS is optional: if the user denied location permission the coordinates are null.
"""
import datetime
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from auth import get_current_user, require_roles
from business_time import ist_now, today_ist
from auth import get_tenant_db
from models import Employee, Role
from models.attendance import StaffAttendance

router = APIRouter(prefix="/attendance", tags=["attendance"], dependencies=[Depends(get_current_user)])


# ── Pydantic schemas ────────────────────────────────────────────────────────

class CheckinBody(BaseModel):
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


class AttendanceResponse(BaseModel):
    id: int
    date: datetime.date
    checkin_at: datetime.datetime
    checkout_at: datetime.datetime | None
    checkin_lat: float | None
    checkin_lng: float | None
    is_open: bool  # True when the session has no checkout_at yet

    class Config:
        from_attributes = True


# ── Helpers ─────────────────────────────────────────────────────────────────

def _to_response(record: StaffAttendance) -> AttendanceResponse:
    return AttendanceResponse(
        id=record.id,
        date=record.date,
        checkin_at=record.checkin_at,
        checkout_at=record.checkout_at,
        checkin_lat=record.checkin_lat,
        checkin_lng=record.checkin_lng,
        is_open=record.checkout_at is None,
    )


def _today_record(db: Session, employee_id: int) -> StaffAttendance | None:
    """Return today's attendance row for the employee, or None."""
    return (
        db.query(StaffAttendance)
        .filter(
            StaffAttendance.employee_id == employee_id,
            StaffAttendance.date == today_ist(),
        )
        .first()
    )


# ── Endpoints ───────────────────────────────────────────────────────────────

@router.get(
    "/today",
    response_model=AttendanceResponse | None,
    summary="Today's check-in record",
)
def get_today(
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    """
    Returns today's attendance record for the signed-in employee,
    or null (HTTP 200 with a null body) when they have not checked in yet.
    """
    record = _today_record(db, current_user.id)
    return _to_response(record) if record else None


@router.post(
    "/checkin",
    response_model=AttendanceResponse,
    status_code=201,
    summary="Start a field session",
)
def checkin(
    body: CheckinBody,
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    """
    Records the start of today's field session.
    GPS coordinates are optional — send them when the app has location permission.
    Returns 409 when the employee has already checked in today.
    """
    if getattr(current_user, "_role_slug", None) != "sales_executive":
        raise HTTPException(status_code=403, detail="Check-in is only available for field staff.")

    existing = _today_record(db, current_user.id)
    if existing:
        raise HTTPException(status_code=409, detail="Already checked in today")

    record = StaffAttendance(
        employee_id=current_user.id,
        date=today_ist(),
        checkin_at=ist_now(),
        checkin_lat=body.latitude,
        checkin_lng=body.longitude,
    )
    db.add(record)
    try:
        db.commit()
    except IntegrityError:
        # Two taps can race past the check above; the unique (employee, date)
        # constraint then rejects the second insert. Report it as the same 409.
        db.rollback()
        raise HTTPException(status_code=409, detail="Already checked in today")
    db.refresh(record)
    return _to_response(record)


@router.post(
    "/checkout",
    response_model=AttendanceResponse,
    summary="End the current field session",
)
def checkout(
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    """
    Records the end of today's field session.
    Returns 404 when no check-in exists for today,
    and 409 when they have already checked out.
    """
    record = _today_record(db, current_user.id)
    if record is None:
        raise HTTPException(status_code=404, detail="No check-in found for today")
    if record.checkout_at is not None:
        raise HTTPException(status_code=409, detail="Already checked out today")

    record.checkout_at = ist_now()
    db.commit()
    return _to_response(record)


class AttendanceListRow(BaseModel):
    employee_id: int
    name: str
    status: str
    checkin_at: datetime.datetime | None
    checkout_at: datetime.datetime | None
    duration_minutes: int | None


@router.get(
    "/list",
    response_model=list[AttendanceListRow],
    summary="Field staff attendance for a date (admin/manager)",
    dependencies=[Depends(require_roles("admin", "manager"))],
)
def list_attendance(
    date: str | None = None,
    db: Session = Depends(get_tenant_db),
):
    """
    Lists every active sales_executive with their attendance for the date.
    status: "absent" (no record), "active" (checked in, not out), "checked_out" (duration set).
    Date defaults to today (IST); any past date is allowed.
    """
    if date is None:
        day = today_ist()
    else:
        try:
            day = datetime.date.fromisoformat(date)
        except ValueError as error:
            raise HTTPException(status_code=422, detail="date must be YYYY-MM-DD") from error

    staff = (
        db.query(Employee)
        .join(Role, Role.id == Employee.role_id)
        .filter(
            Role.slug == "sales_executive",
            Employee.is_active == 1,
            Employee.deleted_at.is_(None),
        )
        .order_by(Employee.name.asc())
        .all()
    )
    records = {
        row.employee_id: row
        for row in db.query(StaffAttendance).filter(
            StaffAttendance.date == day,
            StaffAttendance.employee_id.in_([employee.id for employee in staff]),
        )
    } if staff else {}

    rows = []
    for employee in staff:
        record = records.get(employee.id)
        if record is None:
            status, duration = "absent", None
            checkin_at = checkout_at = None
        else:
            checkin_at, checkout_at = record.checkin_at, record.checkout_at
            if checkout_at is None:
                status, duration = "active", None
            else:
                status = "checked_out"
                duration = int((checkout_at - checkin_at).total_seconds() // 60)
        rows.append(AttendanceListRow(
            employee_id=employee.id,
            name=employee.name or "Ogera user",
            status=status,
            checkin_at=checkin_at,
            checkout_at=checkout_at,
            duration_minutes=duration,
        ))
    return rows
