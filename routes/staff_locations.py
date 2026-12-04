"""
Staff location streaming — receives live GPS pings from the mobile foreground service.

WHAT THIS FILE DOES:
    POST /staff/location     — upsert the current employee's live GPS position.
    GET  /staff/locations/live — field staff positions for managers, flagging checked-in
                               staff whose location has stopped arriving.
    GET  /staff/location/me  — read back the employee's own last known position.

TIMES:
    Each ping carries the device time it was taken (`recorded_at`, UTC). A point that
    was queued offline and uploaded later keeps its real time, so the route and the
    distance stay correct. Points with no device time fall back to the server clock.
    A point already stored for the same employee and time is ignored (safe retries).
    The live position only moves forward: an older queued point never overwrites a newer one.

WHO CAN USE IT:
    Any active signed-in employee. The mobile foreground service calls this continuously
    while a field session is open (after check-in, before checkout).
"""
import bisect
import datetime
import math
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from auth import get_current_user, require_roles
from auth import get_tenant_db
from business_time import ist_day_bounds, server_offset, today_ist
from models import Contact, Employee, Interaction, Role
from models.attendance import StaffAttendance
from models.lead import Lead
from models.staff_location import StaffLocation
from models.staff_location_history import StaffLocationHistory

router = APIRouter(prefix="/staff", tags=["staff-location"], dependencies=[Depends(get_current_user)])

# Device clocks can run a little ahead; anything further in the future is treated as "now".
FUTURE_SKEW = datetime.timedelta(minutes=2)
# GPS fixes worse than this are not used for distance.
MAX_ACCURACY_M = 100.0
# A step between two points counts as movement only if it exceeds the GPS noise
# at its ends, with this floor. Stops small jitter from adding up as distance.
MIN_SEGMENT_M = 15.0
# The phone sends at least one point a minute, even when standing still. A checked-in
# person with nothing newer than this is flagged as "location not received".
MISSING_AFTER = datetime.timedelta(minutes=5)


class LocationBody(BaseModel):
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    accuracy_m: float | None = Field(None, ge=0, le=100000)
    # Device time the fix was taken. ISO 8601; a zone suffix is optional and taken as UTC.
    recorded_at: datetime.datetime | None = None


def _device_time_utc(value: datetime.datetime | None) -> datetime.datetime:
    now = datetime.datetime.utcnow()
    if value is None:
        return now
    if value.tzinfo is not None:
        value = value.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return now if value > now + FUTURE_SKEW else value


class LocationResponse(BaseModel):
    latitude: float
    longitude: float
    recorded_at: datetime.datetime


class LocationUpdateResponse(BaseModel):
    ok: bool
    throttled: bool


@router.get(
    "/location/me",
    response_model=LocationResponse | None,
    summary="My last known GPS position",
)
def get_my_location(
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    """
    Returns the signed-in employee's most recent stored position, or null when
    no ping has been received yet. Only the caller's own row is ever read, so
    one employee can never see another employee's location (no IDOR).
    """
    row = (
        db.query(StaffLocation)
        .filter(StaffLocation.employee_id == current_user.id)
        .first()
    )
    if row is None:
        return None
    return LocationResponse(
        latitude=row.latitude,
        longitude=row.longitude,
        recorded_at=row.recorded_at,
    )


@router.post(
    "/location",
    response_model=LocationUpdateResponse,
    summary="Update my live GPS position",
)
def update_location(
    body: LocationBody,
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    """
    Upserts the employee's live position.

    - Every accepted point is appended to the history, stamped with the device time.
    - The live position is replaced only when the point is newer than the stored one.
    - A point already stored for the same time is skipped and returns `throttled: true`
      (HTTP 200). The mobile app treats that as sent, so retries are safe.
    """
    taken_at = _device_time_utc(body.recorded_at)
    duplicate = (
        db.query(StaffLocationHistory.id)
        .filter(
            StaffLocationHistory.employee_id == current_user.id,
            StaffLocationHistory.recorded_at == taken_at,
        )
        .first()
    )
    if duplicate is not None:
        return LocationUpdateResponse(ok=True, throttled=True)

    existing = (
        db.query(StaffLocation)
        .filter(StaffLocation.employee_id == current_user.id)
        .first()
    )
    if existing is None:
        db.add(StaffLocation(
            employee_id=current_user.id,
            latitude=body.latitude,
            longitude=body.longitude,
            accuracy_m=body.accuracy_m,
            recorded_at=taken_at,
        ))
    elif taken_at > existing.recorded_at:
        existing.latitude = body.latitude
        existing.longitude = body.longitude
        existing.accuracy_m = body.accuracy_m
        existing.recorded_at = taken_at

    # Live position and history point go into one commit so a DB failure can't
    # leave the live dot updated but the history row missing.
    db.add(StaffLocationHistory(
        employee_id=current_user.id,
        latitude=body.latitude,
        longitude=body.longitude,
        accuracy_m=body.accuracy_m,
        recorded_at=taken_at,
    ))
    db.commit()
    return LocationUpdateResponse(ok=True, throttled=False)


class LiveStaffResponse(BaseModel):
    userId: int
    name: str
    phone: str | None
    latitude: float | None
    longitude: float | None
    address: str | None = None
    recordedAt: datetime.datetime | None
    state: str
    colorIndex: int
    onDuty: bool = False
    # Set only for checked-in staff whose location stopped arriving (naive UTC).
    missingSince: datetime.datetime | None = None


class RoutePointResponse(BaseModel):
    latitude: float
    longitude: float
    address: str | None = None
    recordedAt: datetime.datetime
    state: str


class RouteResponse(BaseModel):
    points: list[RoutePointResponse]
    stops: list[dict] = []
    distanceMeters: float
    distanceKm: float = 0.0
    firstSeen: datetime.datetime | None = None
    lastSeen: datetime.datetime | None = None


def _manager(current_user: Employee = Depends(require_roles("admin", "manager"))) -> Employee:
    return current_user


def _route_distance_m(rows: list[StaffLocationHistory]) -> float:
    """
    Distance walked over one day's stored points, in metres.

    - Points with a fix worse than MAX_ACCURACY_M are skipped (indoor drift).
    - A step counts only when it is longer than the GPS noise at its two ends
      (the larger accuracy, or MIN_SEGMENT_M when unknown), so a stationary
      phone does not add up jitter.
    """
    good = [row for row in rows if row.accuracy_m is None or row.accuracy_m <= MAX_ACCURACY_M]
    total = 0.0
    for previous, current in zip(good, good[1:]):
        step = _haversine_m(previous.latitude, previous.longitude, current.latitude, current.longitude)
        noise = max(previous.accuracy_m or 0.0, current.accuracy_m or 0.0, MIN_SEGMENT_M)
        if step >= noise:
            total += step
    return total


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlam = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 6371000 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _missing_since(
    now: datetime.datetime,
    checkin_at: datetime.datetime,
    last_point_at: datetime.datetime | None,
) -> datetime.datetime | None:
    """When a checked-in person's location stopped arriving, or None while it is fresh."""
    # checkin_at is stored on the business clock, points in UTC.
    last = _as_naive_utc(checkin_at) - server_offset()
    if last_point_at is not None:
        last = max(last, _as_naive_utc(last_point_at))
    return last if now - last > MISSING_AFTER else None


@router.get("/locations/live", response_model=list[LiveStaffResponse], dependencies=[Depends(_manager)])
def get_live_staff(db: Session = Depends(get_tenant_db)):
    field_staff = (
        Employee.is_active == 1,
        Employee.deleted_at.is_(None),
        Role.slug == "sales_executive",
    )
    rows = (
        db.query(StaffLocation, Employee)
        .join(Employee, Employee.id == StaffLocation.employee_id)
        .join(Role, Role.id == Employee.role_id)
        .filter(*field_staff)
        .all()
    )
    on_duty = (
        db.query(StaffAttendance.checkin_at, Employee)
        .join(Employee, Employee.id == StaffAttendance.employee_id)
        .join(Role, Role.id == Employee.role_id)
        .filter(
            StaffAttendance.date == today_ist(),
            StaffAttendance.checkout_at.is_(None),
            *field_staff,
        )
        .all()
    )
    checkins = {employee.id: checkin_at for checkin_at, employee in on_duty}
    located = {employee.id for _, employee in rows}
    # Checked-in staff who never sent a point have no live row but must still show.
    entries = [(location, employee) for location, employee in rows]
    entries += [(None, employee) for _, employee in on_duty if employee.id not in located]
    entries.sort(key=lambda entry: (entry[1].name or "").lower())

    recent_pings: dict[int, list[StaffLocationHistory]] = {}
    if rows:
        history = (
            db.query(StaffLocationHistory)
            .filter(StaffLocationHistory.employee_id.in_([employee.id for _, employee in rows]))
            .order_by(StaffLocationHistory.employee_id, StaffLocationHistory.recorded_at.desc())
            .all()
        )
        for ping in history:
            bucket = recent_pings.setdefault(ping.employee_id, [])
            if len(bucket) < 2:
                bucket.append(ping)

    now = datetime.datetime.utcnow()
    result = []
    for index, (location, employee) in enumerate(entries):
        recorded_at = location.recorded_at if location else None
        if recorded_at is None or (now - _as_naive_utc(recorded_at)).total_seconds() > 180:
            state = "connection_lost"
        else:
            pings = recent_pings.get(employee.id, [])
            moved = (
                _haversine_m(pings[0].latitude, pings[0].longitude, pings[1].latitude, pings[1].longitude)
                if len(pings) == 2 else 0.0
            )
            state = "moving" if moved >= 50 else "idle"
        result.append(LiveStaffResponse(
            userId=employee.id,
            name=employee.name or "Ogera user",
            phone=employee.phone,
            latitude=location.latitude if location else None,
            longitude=location.longitude if location else None,
            recordedAt=recorded_at,
            state=state,
            colorIndex=index,
            onDuty=employee.id in checkins,
            missingSince=(
                _missing_since(now, checkins[employee.id], recorded_at)
                if employee.id in checkins else None
            ),
        ))
    return result


@router.get(
    "/location/history",
    response_model=list[RoutePointResponse],
    summary="My location history for a day",
)
def get_my_location_history(
    date: str,
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    """Returns only the signed-in employee's server-accepted route points."""
    try:
        day = datetime.date.fromisoformat(date)
    except ValueError as error:
        raise HTTPException(status_code=422, detail="date must be YYYY-MM-DD") from error
    start, end = ist_day_bounds(day)
    rows = (
        db.query(StaffLocationHistory)
        .filter(
            StaffLocationHistory.employee_id == current_user.id,
            StaffLocationHistory.recorded_at >= start,
            StaffLocationHistory.recorded_at < end,
        )
        .order_by(StaffLocationHistory.recorded_at.asc())
        .all()
    )
    return [RoutePointResponse(
        latitude=row.latitude,
        longitude=row.longitude,
        recordedAt=row.recorded_at,
        state="saved",
    ) for row in rows]


@router.get("/locations/history", response_model=RouteResponse, dependencies=[Depends(_manager)])
def get_staff_history(userId: int, date: str, db: Session = Depends(get_tenant_db)):
    try:
        day = datetime.date.fromisoformat(date)
    except ValueError as error:
        raise HTTPException(status_code=422, detail="date must be YYYY-MM-DD") from error
    if not db.query(Employee).filter(Employee.id == userId, Employee.deleted_at.is_(None)).first():
        raise HTTPException(status_code=404, detail="Employee not found")
    start, end = ist_day_bounds(day)
    rows = (
        db.query(StaffLocationHistory)
        .filter(
            StaffLocationHistory.employee_id == userId,
            StaffLocationHistory.recorded_at >= start,
            StaffLocationHistory.recorded_at < end,
        )
        .order_by(StaffLocationHistory.recorded_at.asc())
        .all()
    )
    points = [RoutePointResponse(
        latitude=row.latitude,
        longitude=row.longitude,
        recordedAt=row.recorded_at,
        state="moving",
    ) for row in rows]
    distance = _route_distance_m(rows)
    return RouteResponse(
        points=points,
        distanceMeters=round(distance, 1),
        distanceKm=round(distance / 1000, 2),
        firstSeen=points[0].recordedAt if points else None,
        lastSeen=points[-1].recordedAt if points else None,
    )


class TimelineEvent(BaseModel):
    type: str
    timestamp: datetime.datetime
    label: str
    lat: float | None
    lng: float | None
    entity_id: int
    entity_type: str


class DayTimelineResponse(BaseModel):
    route: list[RoutePointResponse]
    events: list[TimelineEvent]
    distanceKm: float = 0.0


EVENT_MATCH_WINDOW = datetime.timedelta(minutes=20)
ROUTE_SAMPLE_INTERVAL = datetime.timedelta(minutes=5)


def _sample_pings(pings: list) -> list:
    """One route point per ROUTE_SAMPLE_INTERVAL, always keeping the first and the latest ping."""
    if len(pings) <= 2:
        return list(pings)
    kept = [pings[0]]
    for ping in pings[1:-1]:
        if ping.recorded_at - kept[-1].recorded_at >= ROUTE_SAMPLE_INTERVAL:
            kept.append(ping)
    kept.append(pings[-1])
    return kept


def _as_naive_utc(value: datetime.datetime) -> datetime.datetime:
    """Stored timestamps are naive UTC. Some columns come back timezone-aware, and comparing the two kinds raises TypeError."""
    if value.tzinfo is None:
        return value
    return value.astimezone(datetime.timezone.utc).replace(tzinfo=None)


def _nearest_ping(timestamp: datetime.datetime, times: list[datetime.datetime], pings: list) -> object | None:
    """Closest ping within EVENT_MATCH_WINDOW. `times` and `pings` are the same length, sorted by time.

    `times` must already be naive UTC (see `_as_naive_utc`). Binary search finds the two neighbours,
    so each event costs O(log n) instead of a scan of the whole day.
    """
    if not pings:
        return None
    timestamp = _as_naive_utc(timestamp)
    index = bisect.bisect_left(times, timestamp)
    best = None
    best_gap = EVENT_MATCH_WINDOW
    for candidate in (index - 1, index):
        if 0 <= candidate < len(pings):
            gap = abs(times[candidate] - timestamp)
            if gap <= best_gap:
                best, best_gap = candidate, gap
    return pings[best] if best is not None else None


@router.get(
    "/locations/day-timeline",
    response_model=DayTimelineResponse,
    dependencies=[Depends(_manager)],
    summary="Route and contact/activity events for one staff member on a day",
)
def get_day_timeline(userId: int, date: str, db: Session = Depends(get_tenant_db)):
    try:
        day = datetime.date.fromisoformat(date)
    except ValueError as error:
        raise HTTPException(status_code=422, detail="date must be YYYY-MM-DD") from error
    start, end = ist_day_bounds(day)

    # Only the columns the response needs, so no full ORM objects are built. Each query is one round trip
    # to the database, so keep the number of queries small.
    pings = db.execute(
        select(
            StaffLocationHistory.latitude,
            StaffLocationHistory.longitude,
            StaffLocationHistory.accuracy_m,
            StaffLocationHistory.recorded_at,
        )
        .where(
            StaffLocationHistory.employee_id == userId,
            StaffLocationHistory.recorded_at >= start,
            StaffLocationHistory.recorded_at < end,
        )
        .order_by(StaffLocationHistory.recorded_at.asc())
    ).all()
    ping_times = [_as_naive_utc(ping.recorded_at) for ping in pings]
    route = [RoutePointResponse(
        latitude=ping.latitude,
        longitude=ping.longitude,
        recordedAt=ping.recorded_at,
        state="saved",
    ) for ping in _sample_pings(pings)]

    contacts = db.execute(
        select(Contact.id, Contact.name, Contact.created_at)
        .where(Contact.created_by == userId, Contact.created_at >= start, Contact.created_at < end)
    ).all()
    leads = db.execute(
        select(Lead.id, Lead.first_name, Lead.last_name, Lead.created_at)
        .where(
            Lead.created_by == userId,
            Lead.created_at >= start,
            Lead.created_at < end,
            Lead.deleted_at.is_(None),
        )
    ).all()
    interactions = db.execute(
        select(
            Interaction.entity_id,
            Interaction.entity_type,
            Interaction.logged_at,
            Interaction.activity_type,
            Interaction.custom_label,
        )
        .where(
            Interaction.done_by == userId,
            Interaction.kind == "log",
            Interaction.logged_at >= start,
            Interaction.logged_at < end,
        )
    ).all()

    events: list[TimelineEvent] = []
    for contact in contacts:
        events.append(TimelineEvent(
            type="contact_added",
            timestamp=contact.created_at,
            label=contact.name or "Contact",
            lat=None, lng=None,
            entity_id=contact.id,
            entity_type="contact",
        ))
    for lead in leads:
        match = _nearest_ping(lead.created_at, ping_times, pings)
        name = " ".join(part for part in (lead.first_name, lead.last_name) if part) or "Lead"
        events.append(TimelineEvent(
            type="lead_added",
            timestamp=lead.created_at,
            label=name,
            lat=match.latitude if match else None,
            lng=match.longitude if match else None,
            entity_id=lead.id,
            entity_type="lead",
        ))
    for interaction in interactions:
        match = _nearest_ping(interaction.logged_at, ping_times, pings)
        events.append(TimelineEvent(
            type="field_visit" if interaction.activity_type == "field_visit" else "activity",
            timestamp=interaction.logged_at,
            label=interaction.custom_label or interaction.activity_type or "Activity",
            lat=match.latitude if match else None,
            lng=match.longitude if match else None,
            entity_id=interaction.entity_id,
            entity_type=interaction.entity_type,
        ))
    events.sort(key=lambda event: _as_naive_utc(event.timestamp))
    return DayTimelineResponse(
        route=route,
        events=events,
        distanceKm=round(_route_distance_m(pings) / 1000, 2),
    )
