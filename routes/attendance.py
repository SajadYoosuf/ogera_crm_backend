"""
Attendance routes — daily field check-in / check-out and monthly history.

WHAT THIS FILE DOES:
    POST /attendance/checkin        — start today's field session (GPS point recorded)
    POST /attendance/checkout       — end today's field session
    GET  /attendance/today          — return today's attendance record (or null if not checked in)
    GET  /attendance/month          — full month calendar with per-day status and summary stats

WHO CAN USE IT:
    Any active signed-in employee. Admin and manager may check in, but in practice
    only field staff use this from the mobile app.
    GET /attendance/month: any employee sees their own data; admin/manager may pass userId.

BUSINESS RULES:
    - One session per employee per IST calendar day. A second check-in returns 409.
    - Checkout is only allowed when an open session exists for today.
    - GPS is optional: if the user denied location permission the coordinates are null.
"""
import calendar
import datetime
from collections import defaultdict
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from auth import get_current_user, require_roles
from business_time import ist_now, today_ist, server_offset
from auth import get_tenant_db
from models import Employee, Role
from models.attendance import StaffAttendance
from models.staff_location_history import StaffLocationHistory
from routes.staff_locations import _route_distance_m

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


# ── Month endpoint schemas ──────────────────────────────────────────────────

class DayAttendance(BaseModel):
    date: datetime.date
    status: str  # present | active | absent | off | future
    checkin_at: datetime.datetime | None
    checkout_at: datetime.datetime | None
    duration_minutes: int | None
    distance_km: float | None

    class Config:
        from_attributes = True


class MonthSummary(BaseModel):
    present_days: int
    absent_days: int
    total_hours: float
    total_km: float
    avg_checkin_time: str | None  # "HH:MM"


class MonthAttendanceResponse(BaseModel):
    year: int
    month: int
    days: list[DayAttendance]
    summary: MonthSummary


@router.get(
    "/month",
    response_model=MonthAttendanceResponse,
    summary="Monthly attendance calendar",
)
def get_month(
    year: int = Query(..., ge=2020, le=2100),
    month: int = Query(..., ge=1, le=12),
    userId: int | None = Query(None),
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    """
    Returns one entry per calendar day for the requested month: status, times, duration
    and distance km. Also returns a summary (present days, absent days, total hours,
    total km, avg check-in time).

    - Any employee can call this for their own data (omit userId or pass their own id).
    - Admin / manager may pass userId to view another employee's month.
    - status values: present (checked in + out), active (checked in, session open),
      absent (no record on a weekday), off (Sunday with no record), future (day > today).
    """
    # Resolve target employee
    if userId is not None and userId != current_user.id:
        role_slug = getattr(current_user, "_role_slug", None)
        if role_slug not in ("admin", "manager"):
            raise HTTPException(
                status_code=403,
                detail="Only admins and managers can view another employee's attendance.",
            )
        if not db.query(Employee).filter(Employee.id == userId, Employee.deleted_at.is_(None)).first():
            raise HTTPException(status_code=404, detail="Employee not found.")
        employee_id = userId
    else:
        employee_id = current_user.id

    today = today_ist()
    _, days_in_month = calendar.monthrange(year, month)
    first_day = datetime.date(year, month, 1)
    last_day = datetime.date(year, month, days_in_month)

    # One query: all attendance records for the month
    attendance_rows = (
        db.query(StaffAttendance)
        .filter(
            StaffAttendance.employee_id == employee_id,
            StaffAttendance.date >= first_day,
            StaffAttendance.date <= last_day,
        )
        .all()
    )
    attendance_by_date: dict[datetime.date, StaffAttendance] = {row.date: row for row in attendance_rows}

    # One query: all location history pings for the month (B5)
    offset = server_offset()
    month_start_utc = datetime.datetime.combine(first_day, datetime.time.min) - offset
    month_end_utc = datetime.datetime.combine(last_day, datetime.time.min) - offset + datetime.timedelta(days=1)
    location_rows = (
        db.query(StaffLocationHistory)
        .filter(
            StaffLocationHistory.employee_id == employee_id,
            StaffLocationHistory.recorded_at >= month_start_utc,
            StaffLocationHistory.recorded_at < month_end_utc,
        )
        .order_by(StaffLocationHistory.recorded_at.asc())
        .all()
    )

    # Group pings by business calendar day
    pings_by_day: dict[datetime.date, list] = defaultdict(list)
    for ping in location_rows:
        pings_by_day[(ping.recorded_at + offset).date()].append(ping)

    # Precompute km per day (avoids calling _route_distance_m twice per day)
    km_by_day: dict[datetime.date, float] = {
        day: round(_route_distance_m(pings) / 1000, 2)
        for day, pings in pings_by_day.items()
    }

    # Build per-day entries and accumulators for summary
    days_out: list[DayAttendance] = []
    present_days = 0
    absent_days = 0
    total_minutes = 0
    checkin_minutes: list[int] = []  # minutes-since-midnight in business time

    for n in range(days_in_month):
        day = first_day + datetime.timedelta(days=n)
        record = attendance_by_date.get(day)
        distance_km = km_by_day.get(day)

        if day > today:
            status = "future"
            checkin_at = checkout_at = None
            duration_minutes = None
            distance_km = None
        elif record is None:
            status = "off" if day.weekday() == 6 else "absent"
            checkin_at = checkout_at = None
            duration_minutes = None
            distance_km = None
        elif record.checkout_at is None:
            status = "active"
            checkin_at = record.checkin_at
            checkout_at = None
            duration_minutes = None
        else:
            status = "present"
            checkin_at = record.checkin_at
            checkout_at = record.checkout_at
            duration_minutes = int((checkout_at - checkin_at).total_seconds() // 60)

        if status == "present":
            present_days += 1
            total_minutes += duration_minutes or 0
        elif status == "absent":
            absent_days += 1

        if record is not None and record.checkin_at is not None and status in ("present", "active"):
            # checkin_at is stored as local business time (via ist_now()), not UTC
            checkin_minutes.append(record.checkin_at.hour * 60 + record.checkin_at.minute)

        days_out.append(DayAttendance(
            date=day,
            status=status,
            checkin_at=checkin_at,
            checkout_at=checkout_at,
            duration_minutes=duration_minutes,
            distance_km=distance_km,
        ))

    avg_checkin_time: str | None = None
    if checkin_minutes:
        avg_m = sum(checkin_minutes) // len(checkin_minutes)
        avg_checkin_time = f"{avg_m // 60:02d}:{avg_m % 60:02d}"

    summary = MonthSummary(
        present_days=present_days,
        absent_days=absent_days,
        total_hours=round(total_minutes / 60, 1),
        total_km=round(sum(km_by_day.values()), 2),
        avg_checkin_time=avg_checkin_time,
    )
    return MonthAttendanceResponse(year=year, month=month, days=days_out, summary=summary)


# ── Admin attendance list ────────────────────────────────────────────────────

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
