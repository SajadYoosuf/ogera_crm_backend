"""
Tests for the staff location endpoints the field map reads:
  GET /staff/locations/live
  GET /staff/locations/day-timeline
  GET /staff/locations/history

Days follow the business clock. The server offset is pinned to +05:30 (IST) so the result
does not depend on the timezone of the machine running the tests.
"""
import datetime

import pytest

import business_time
from database import SessionLocal
from models import Contact, Employee, Interaction
from models.attendance import StaffAttendance
from models.lead import Lead
from models.staff_location import StaffLocation
from models.staff_location_history import StaffLocationHistory

DAY = datetime.date(2025, 6, 2)
BASE = "/api/v1/staff/locations"


@pytest.fixture(autouse=True)
def ist_clock(monkeypatch):
    monkeypatch.setattr(business_time, "server_offset", lambda: datetime.timedelta(hours=5, minutes=30))


def _at(hour: int, minute: int = 0, second: int = 0) -> datetime.datetime:
    return datetime.datetime(DAY.year, DAY.month, DAY.day, hour, minute, second)


def _id_of(client, headers) -> int:
    return client.get("/api/v1/auth/me", headers=headers).json()["employee"]["id"]


def _ping(db, employee_id: int, at: datetime.datetime, lat: float = 11.0, lng: float = 75.8) -> None:
    db.add(StaffLocationHistory(employee_id=employee_id, latitude=lat, longitude=lng, recorded_at=at))


def _live(db, employee_id: int, at: datetime.datetime, lat: float = 11.0, lng: float = 75.8) -> None:
    db.add(StaffLocation(employee_id=employee_id, latitude=lat, longitude=lng, recorded_at=at))


def _day_timeline(client, headers, user_id: int):
    return client.get(f"{BASE}/day-timeline?userId={user_id}&date={DAY.isoformat()}", headers=headers)


@pytest.fixture()
def anu(client, login):
    headers, _ = login("anu")
    return headers, _id_of(client, headers)


@pytest.fixture()
def manager_headers(login):
    headers, _ = login("manager")
    return headers


# ── live ─────────────────────────────────────────────────────────────────────────────────────

def test_live_lists_sales_executives_only(client, anu, manager_headers):
    headers, anu_id = anu
    now = datetime.datetime.utcnow()
    with SessionLocal() as db:
        _live(db, anu_id, now)
        admin = db.query(Employee).filter(Employee.email == "admin@example.com").one()
        _live(db, admin.id, now)
        db.commit()

    r = client.get(f"{BASE}/live", headers=manager_headers)
    assert r.status_code == 200, r.text
    assert [row["userId"] for row in r.json()] == [anu_id]


def test_live_state_is_connection_lost_when_the_last_ping_is_old(client, anu, manager_headers):
    _, anu_id = anu
    with SessionLocal() as db:
        _live(db, anu_id, datetime.datetime.utcnow() - datetime.timedelta(minutes=10))
        db.commit()

    row = client.get(f"{BASE}/live", headers=manager_headers).json()[0]
    assert row["state"] == "connection_lost"


def test_live_state_is_moving_when_the_last_two_pings_are_apart(client, anu, manager_headers):
    _, anu_id = anu
    now = datetime.datetime.utcnow()
    with SessionLocal() as db:
        _live(db, anu_id, now)
        _ping(db, anu_id, now - datetime.timedelta(seconds=60), lat=11.000)
        _ping(db, anu_id, now - datetime.timedelta(seconds=30), lat=11.001)  # about 111 m away
        db.commit()

    row = client.get(f"{BASE}/live", headers=manager_headers).json()[0]
    assert row["state"] == "moving"


def test_live_requires_a_manager(client, anu):
    headers, _ = anu
    assert client.get(f"{BASE}/live", headers=headers).status_code == 403


# ── live: location not received ──────────────────────────────────────────────────────────────

def _checkin(db, employee_id: int, ago_minutes: int, checked_out: bool = False) -> None:
    started = business_time.ist_now() - datetime.timedelta(minutes=ago_minutes)
    db.add(StaffAttendance(
        employee_id=employee_id,
        date=business_time.today_ist(),
        checkin_at=started,
        checkout_at=business_time.ist_now() if checked_out else None,
    ))


@pytest.mark.parametrize(
    ("checkin_ago", "point_ago", "checked_out", "missing"),
    [
        (60, 10, False, True),    # silent for 10 minutes while on duty
        (60, 1, False, False),    # fresh
        (60, 10, True, False),    # checked out: silence is expected
        (2, 600, False, False),   # just checked in, only an old point so far
        (20, 600, False, True),   # checked in 20 minutes ago, nothing since
    ],
)
def test_live_flags_on_duty_staff_whose_location_stopped(
    client, anu, manager_headers, checkin_ago, point_ago, checked_out, missing
):
    _, anu_id = anu
    with SessionLocal() as db:
        _live(db, anu_id, datetime.datetime.utcnow() - datetime.timedelta(minutes=point_ago))
        _checkin(db, anu_id, checkin_ago, checked_out)
        db.commit()

    row = client.get(f"{BASE}/live", headers=manager_headers).json()[0]
    assert row["onDuty"] is (not checked_out)
    assert (row["missingSince"] is not None) is missing


def test_live_lists_on_duty_staff_who_never_sent_a_point(client, anu, manager_headers):
    _, anu_id = anu
    with SessionLocal() as db:
        _checkin(db, anu_id, 15)
        db.commit()

    rows = client.get(f"{BASE}/live", headers=manager_headers).json()
    assert [row["userId"] for row in rows] == [anu_id]
    assert rows[0]["latitude"] is None
    assert rows[0]["state"] == "connection_lost"
    since = datetime.datetime.fromisoformat(rows[0]["missingSince"])
    expected = datetime.datetime.utcnow() - datetime.timedelta(minutes=15)
    assert abs((since - expected).total_seconds()) < 30


def test_live_does_not_flag_staff_who_are_not_checked_in(client, anu, manager_headers):
    _, anu_id = anu
    with SessionLocal() as db:
        _live(db, anu_id, datetime.datetime.utcnow() - datetime.timedelta(hours=3))
        db.commit()

    row = client.get(f"{BASE}/live", headers=manager_headers).json()[0]
    assert row["onDuty"] is False
    assert row["missingSince"] is None


# ── day timeline: business day ───────────────────────────────────────────────────────────────

def test_day_timeline_takes_pings_from_the_ist_day_only(client, anu, manager_headers):
    _, anu_id = anu
    with SessionLocal() as db:
        _ping(db, anu_id, datetime.datetime(2025, 6, 1, 18, 0))   # 23:30 IST on 1 June: excluded
        _ping(db, anu_id, datetime.datetime(2025, 6, 1, 19, 0))   # 00:30 IST on 2 June: included
        _ping(db, anu_id, _at(10, 0))                            # 15:30 IST: included
        _ping(db, anu_id, datetime.datetime(2025, 6, 2, 18, 45))  # 00:15 IST on 3 June: excluded
        db.commit()

    r = _day_timeline(client, manager_headers, anu_id)
    assert r.status_code == 200, r.text
    times = [point["recordedAt"] for point in r.json()["route"]]
    assert times == ["2025-06-01T19:00:00", "2025-06-02T10:00:00"]


def test_history_endpoint_uses_the_same_ist_day(client, anu, manager_headers):
    _, anu_id = anu
    with SessionLocal() as db:
        _ping(db, anu_id, datetime.datetime(2025, 6, 1, 18, 0))  # excluded
        _ping(db, anu_id, datetime.datetime(2025, 6, 1, 19, 0))  # included
        db.commit()

    r = client.get(f"{BASE}/history?userId={anu_id}&date={DAY.isoformat()}", headers=manager_headers)
    assert r.status_code == 200, r.text
    assert len(r.json()["points"]) == 1


# ── day timeline: route sampling ─────────────────────────────────────────────────────────────

def test_route_keeps_one_point_per_five_minutes_and_the_last_ping(client, anu, manager_headers):
    _, anu_id = anu
    with SessionLocal() as db:
        for minute in range(30):  # one ping a minute for 30 minutes
            _ping(db, anu_id, _at(10, minute))
        db.commit()

    route = _day_timeline(client, manager_headers, anu_id).json()["route"]
    minutes = [int(point["recordedAt"][14:16]) for point in route]
    assert minutes == [0, 5, 10, 15, 20, 25, 29]


def test_distance_still_uses_every_ping_not_the_sampled_route(client, anu, manager_headers):
    _, anu_id = anu
    with SessionLocal() as db:
        for minute in range(30):
            _ping(db, anu_id, _at(10, minute), lat=11.0 + minute * 0.0005)  # about 55 m a minute
        db.commit()

    body = _day_timeline(client, manager_headers, anu_id).json()
    assert len(body["route"]) == 7
    assert body["distanceKm"] > 1.5  # 29 steps of about 55 m


# ── day timeline: events ─────────────────────────────────────────────────────────────────────

def test_timeline_lists_contacts_leads_and_field_activity_in_time_order(client, anu, manager_headers):
    _, anu_id = anu
    with SessionLocal() as db:
        raj = db.query(Employee).filter(Employee.email == "raj@example.com").one()
        contact = Contact(name="Ahmed Traders", phone="9000000101", contact_type="consumer",
                          assigned_to=anu_id, created_by=anu_id, created_at=_at(11, 0))
        db.add(contact)
        db.flush()
        db.add(Lead(first_name="Lead", last_name="Person", phone="9000000102", phone_key="9000000102",
                    status="new", assigned_to=anu_id, created_by=anu_id, created_at=_at(12, 0)))
        db.add(Lead(first_name="Other", phone="9000000103", phone_key="9000000103",
                    status="new", assigned_to=raj.id, created_by=raj.id, created_at=_at(12, 30)))
        db.add(Lead(first_name="Deleted", phone="9000000104", phone_key="9000000104",
                    status="new", assigned_to=anu_id, created_by=anu_id, created_at=_at(13, 0),
                    deleted_at=_at(13, 5)))
        db.add(Interaction(entity_type="contact", entity_id=contact.id, kind="log", activity_type="field_visit",
                           logged_at=_at(13, 30), done_by=anu_id))
        _ping(db, anu_id, _at(12, 0, 20), lat=10.5, lng=76.1)  # matches the lead at 12:00
        db.commit()

    events = _day_timeline(client, manager_headers, anu_id).json()["events"]
    assert [event["type"] for event in events] == ["contact_added", "lead_added", "field_visit"]
    assert events[0]["label"] == "Ahmed Traders"
    assert events[1]["label"] == "Lead Person"
    assert events[1]["entity_type"] == "lead"
    assert (events[1]["lat"], events[1]["lng"]) == (10.5, 76.1)
    assert events[0]["lat"] is None
