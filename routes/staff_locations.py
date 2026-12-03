"""
Staff location streaming — receives live GPS pings from the mobile foreground service.

WHAT THIS FILE DOES:
    POST /staff/location     — upsert the current employee's live GPS position.
    GET  /staff/location/me  — read back the employee's own last known position.

THROTTLE:
    The server ignores a ping that arrives within THROTTLE_SECONDS of the previous one.
    This prevents the database from being hammered when the device sends many pings
    quickly (e.g. driving). The mobile app sends whenever it moves 50 m, so the
    throttle only kicks in on rapid movement.

WHO CAN USE IT:
    Any active signed-in employee. The mobile foreground service calls this continuously
    while a field session is open (after check-in, before checkout).
"""
import datetime
import math
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from auth import get_current_user, require_roles
from auth import get_tenant_db
from models import Contact, Employee, Interaction, Role
from models.staff_location import StaffLocation
from models.staff_location_history import StaffLocationHistory

router = APIRouter(prefix="/staff", tags=["staff-location"], dependencies=[Depends(get_current_user)])

# How many seconds must pass before we accept another ping from the same employee.
THROTTLE_SECONDS = 30


class LocationBody(BaseModel):
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)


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

    - First call: inserts a new row.
    - Subsequent calls: overwrites the existing row, but only when at least
      THROTTLE_SECONDS have elapsed since the last accepted ping.
    - Returns `throttled: true` (HTTP 200) when the ping is ignored. The mobile
      app can safely discard this response — there is nothing to retry.
    """
    now = datetime.datetime.utcnow()
    existing = (
        db.query(StaffLocation)
        .filter(StaffLocation.employee_id == current_user.id)
        .first()
    )

    if existing is not None:
        elapsed = (now - existing.recorded_at).total_seconds()
        if elapsed < THROTTLE_SECONDS:
            return LocationUpdateResponse(ok=True, throttled=True)
        existing.latitude = body.latitude
        existing.longitude = body.longitude
        existing.recorded_at = now
    else:
        db.add(StaffLocation(
            employee_id=current_user.id,
            latitude=body.latitude,
            longitude=body.longitude,
            recorded_at=now,
        ))

    # Both the live-position upsert and the history point go into one commit so
    # a DB failure can't leave the live dot updated but the history row missing.
    db.add(StaffLocationHistory(
        employee_id=current_user.id,
        latitude=body.latitude,
        longitude=body.longitude,
        recorded_at=now,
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
    firstSeen: datetime.datetime | None = None
    lastSeen: datetime.datetime | None = None


def _manager(current_user: Employee = Depends(require_roles("admin", "manager"))) -> Employee:
    return current_user


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlam = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 6371000 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


@router.get("/locations/live", response_model=list[LiveStaffResponse], dependencies=[Depends(_manager)])
def get_live_staff(db: Session = Depends(get_tenant_db)):
    rows = (
        db.query(StaffLocation, Employee)
        .join(Employee, Employee.id == StaffLocation.employee_id)
        .join(Role, Role.id == Employee.role_id)
        .filter(
            Employee.is_active == 1,
            Employee.deleted_at.is_(None),
            Role.slug == "sales_executive",
        )
        .order_by(Employee.name.asc())
        .all()
    )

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
    for index, (location, employee) in enumerate(rows):
        age = (now - location.recorded_at).total_seconds()
        if age > 180:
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
            latitude=location.latitude,
            longitude=location.longitude,
            recordedAt=location.recorded_at,
            state=state,
            colorIndex=index,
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
    start = datetime.datetime.combine(day, datetime.time.min)
    end = start + datetime.timedelta(days=1)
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
    start = datetime.datetime.combine(day, datetime.time.min)
    end = start + datetime.timedelta(days=1)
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
    distance = 0.0
    for previous, current in zip(points, points[1:]):
        lat1, lat2 = math.radians(previous.latitude), math.radians(current.latitude)
        dlat = lat2 - lat1
        dlon = math.radians(current.longitude - previous.longitude)
        a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
        distance += 6371000 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return RouteResponse(
        points=points,
        distanceMeters=round(distance, 1),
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


EVENT_MATCH_WINDOW = datetime.timedelta(minutes=20)


def _nearest_ping(timestamp: datetime.datetime, route: list[StaffLocationHistory]) -> StaffLocationHistory | None:
    best = None
    best_gap = EVENT_MATCH_WINDOW
    for ping in route:
        gap = abs(ping.recorded_at - timestamp)
        if gap <= best_gap:
            best, best_gap = ping, gap
    return best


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
    start = datetime.datetime.combine(day, datetime.time.min)
    end = start + datetime.timedelta(days=1)

    pings = (
        db.query(StaffLocationHistory)
        .filter(
            StaffLocationHistory.employee_id == userId,
            StaffLocationHistory.recorded_at >= start,
            StaffLocationHistory.recorded_at < end,
        )
        .order_by(StaffLocationHistory.recorded_at.asc())
        .all()
    )
    route = [RoutePointResponse(
        latitude=ping.latitude,
        longitude=ping.longitude,
        recordedAt=ping.recorded_at,
        state="saved",
    ) for ping in pings]

    contacts = (
        db.query(Contact)
        .filter(Contact.created_by == userId, Contact.created_at >= start, Contact.created_at < end)
        .all()
    )
    interactions = (
        db.query(Interaction)
        .filter(
            Interaction.done_by == userId,
            Interaction.kind == "log",
            Interaction.logged_at >= start,
            Interaction.logged_at < end,
        )
        .all()
    )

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
    for interaction in interactions:
        match = _nearest_ping(interaction.logged_at, pings)
        events.append(TimelineEvent(
            type="field_visit" if interaction.activity_type == "field_visit" else "activity",
            timestamp=interaction.logged_at,
            label=interaction.custom_label or interaction.activity_type or "Activity",
            lat=match.latitude if match else None,
            lng=match.longitude if match else None,
            entity_id=interaction.entity_id,
            entity_type=interaction.entity_type,
        ))
    events.sort(key=lambda event: event.timestamp)
    return DayTimelineResponse(route=route, events=events)
