"""
Tests for GET /attendance/month

Covers:
  - Present day (checked in + out)
  - Absent day (no record, weekday)
  - Open (active) session — no checkout
  - Sunday → "off" status
  - Future day → "future" status
  - Admin can view another employee's month via userId
  - Non-admin cannot view another employee's month
  - Summary accumulators (present_days, absent_days, total_hours, avg_checkin_time)
"""
import datetime

import pytest
from database import SessionLocal
from models.attendance import StaffAttendance
from seed_data import MOBILE_APP


# ── helpers ───────────────────────────────────────────────────────────────────────────────────

def _login(client, key: str) -> dict:
    r = client.post(
        "/api/v1/auth/login",
        json={"email": f"{key}@example.com", "password": "Passw0rd!"},
        headers=MOBILE_APP,
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _month_url(year: int, month: int, user_id: int | None = None) -> str:
    url = f"/api/v1/attendance/month?year={year}&month={month}"
    if user_id is not None:
        url += f"&userId={user_id}"
    return url


def _seed_record(employee_id: int, date: datetime.date, checkin_offset_h: int = 9,
                 checkout_offset_h: int | None = 17) -> None:
    """Insert a StaffAttendance row directly into the test DB."""
    with SessionLocal() as db:
        # checkin_at and checkout_at are stored as UTC naive datetimes.
        # In tests the server runs with the machine's local offset; we store UTC directly.
        checkin_at = datetime.datetime.combine(date, datetime.time(checkin_offset_h, 0))
        checkout_at = (
            datetime.datetime.combine(date, datetime.time(checkout_offset_h, 0))
            if checkout_offset_h is not None else None
        )
        db.add(StaffAttendance(
            employee_id=employee_id,
            date=date,
            checkin_at=checkin_at,
            checkout_at=checkout_at,
        ))
        db.commit()


def _employee_id(client, key: str) -> int:
    headers = _login(client, key)
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["employee"]["id"]


# ── fixtures ──────────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def anu_id(client):
    return _employee_id(client, "anu")


@pytest.fixture()
def anu_headers(client):
    return _login(client, "anu")


@pytest.fixture()
def admin_headers(client):
    return _login(client, "admin")


# ── tests ─────────────────────────────────────────────────────────────────────────────────────

def test_month_contains_all_days(client, anu_headers):
    r = client.get(_month_url(2025, 3), headers=anu_headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["year"] == 2025 and data["month"] == 3
    assert len(data["days"]) == 31


def test_present_day(client, anu_headers, anu_id):
    day = datetime.date(2025, 6, 2)  # a Monday in the past
    _seed_record(anu_id, day, checkin_offset_h=9, checkout_offset_h=17)

    r = client.get(_month_url(2025, 6), headers=anu_headers)
    assert r.status_code == 200, r.text
    days = {d["date"]: d for d in r.json()["days"]}
    entry = days["2025-06-02"]
    assert entry["status"] == "present"
    assert entry["checkin_at"] is not None
    assert entry["checkout_at"] is not None
    assert entry["duration_minutes"] == 480  # 8 h


def test_absent_day(client, anu_headers, anu_id):
    # 2025-06-03 is a Tuesday; no record seeded → absent
    r = client.get(_month_url(2025, 6), headers=anu_headers)
    assert r.status_code == 200, r.text
    days = {d["date"]: d for d in r.json()["days"]}
    entry = days["2025-06-03"]
    assert entry["status"] == "absent"
    assert entry["checkin_at"] is None
    assert entry["duration_minutes"] is None


def test_active_open_session(client, anu_headers, anu_id):
    day = datetime.date(2025, 7, 7)  # a Monday in the past
    _seed_record(anu_id, day, checkin_offset_h=8, checkout_offset_h=None)

    r = client.get(_month_url(2025, 7), headers=anu_headers)
    assert r.status_code == 200, r.text
    days = {d["date"]: d for d in r.json()["days"]}
    entry = days["2025-07-07"]
    assert entry["status"] == "active"
    assert entry["checkin_at"] is not None
    assert entry["checkout_at"] is None
    assert entry["duration_minutes"] is None


def test_sunday_is_off(client, anu_headers):
    # 2025-06-01 is a Sunday; no record → "off"
    r = client.get(_month_url(2025, 6), headers=anu_headers)
    assert r.status_code == 200, r.text
    days = {d["date"]: d for d in r.json()["days"]}
    # Find the first Sunday in June 2025
    sunday = "2025-06-01"
    entry = days[sunday]
    assert entry["status"] == "off"


def test_future_days_status(client, anu_headers):
    # Request a future month; all days should be "future"
    r = client.get(_month_url(2099, 1), headers=anu_headers)
    assert r.status_code == 200, r.text
    statuses = {d["status"] for d in r.json()["days"]}
    assert statuses == {"future"}


def test_summary_present_and_absent_counts(client, anu_headers, anu_id):
    # Seed one present day in a past month; the rest are absent (or off on Sundays)
    _seed_record(anu_id, datetime.date(2025, 5, 5), checkin_offset_h=9, checkout_offset_h=18)

    r = client.get(_month_url(2025, 5), headers=anu_headers)
    assert r.status_code == 200, r.text
    summary = r.json()["summary"]
    assert summary["present_days"] == 1
    assert summary["absent_days"] >= 1  # several weekdays with no record
    assert summary["total_hours"] == 9.0  # 9 h session


def test_summary_avg_checkin_time(client, anu_headers, anu_id):
    # Seed two days: checkin at 08:00 and 10:00; average → 09:00
    _seed_record(anu_id, datetime.date(2025, 8, 4), checkin_offset_h=8, checkout_offset_h=17)
    _seed_record(anu_id, datetime.date(2025, 8, 5), checkin_offset_h=10, checkout_offset_h=18)

    r = client.get(_month_url(2025, 8), headers=anu_headers)
    assert r.status_code == 200, r.text
    summary = r.json()["summary"]
    assert summary["avg_checkin_time"] == "09:00"


def test_admin_can_view_other_employee(client, admin_headers, anu_id):
    r = client.get(_month_url(2025, 6, user_id=anu_id), headers=admin_headers)
    assert r.status_code == 200, r.text
    assert len(r.json()["days"]) == 30  # June has 30 days


def test_non_admin_cannot_view_other_employee(client, anu_headers):
    r = client.get(_month_url(2025, 6, user_id=99999), headers=anu_headers)
    assert r.status_code == 403


def test_invalid_month_param(client, anu_headers):
    r = client.get("/api/v1/attendance/month?year=2025&month=13", headers=anu_headers)
    assert r.status_code == 422
