"""Tasks page filters on GET /lead-tasks: due day, task type, priority, status and contact type.

Runs against the in-memory SQLite app from conftest.py, reusing the helpers from test_lead_tasks.py.
"""
import datetime

import pytest
from sqlalchemy import select

from conftest import SessionLocal
from models import LeadStatus
from business_time import ist_day_start_utc, today_ist

from test_lead_tasks import _lead, _task, _tasks

UTC = datetime.timezone.utc


def _at_ist_noon(day: datetime.date) -> str:
    """ISO timestamp for 12:00 IST on `day` (inside that IST calendar day)."""
    start = ist_day_start_utc(day).replace(tzinfo=UTC)
    return (start + datetime.timedelta(hours=12)).isoformat()


@pytest.fixture(autouse=True)
def _setup(app):
    from models.role import Role
    with SessionLocal() as db:
        for i, (slug, name) in enumerate([("new", "New"), ("contacted", "Contacted"), ("lost", "Lost")]):
            db.add(LeadStatus(slug=slug, name=name, sort_order=i, is_active=True))
        for role in db.scalars(select(Role).where(Role.slug.in_(("admin", "manager")))).all():
            role.see_all_records = True
        db.commit()


def test_priority_and_task_type_filters(client, login):
    admin_h, admin = login("admin")
    lead = _lead(client, admin_h)
    _task(client, admin_h, lead["id"], admin["id"], priority="high", activity_type="phone_call")
    _task(client, admin_h, lead["id"], admin["id"], priority="low", activity_type="whatsapp")

    assert _tasks(client, admin_h, bucket="upcoming", priority="high")["total"] == 1
    assert _tasks(client, admin_h, bucket="upcoming", activity_type="whatsapp")["total"] == 1
    # Counts in the summary follow the filters too.
    narrowed = _tasks(client, admin_h, bucket="upcoming", priority="low")
    assert narrowed["summary"]["upcoming"] == 1
    assert narrowed["items"][0]["priority"] == "low"


def test_due_date_filter_uses_the_ist_day(client, login):
    admin_h, admin = login("admin")
    today = today_ist()
    tomorrow = today + datetime.timedelta(days=1)
    lead = _lead(client, admin_h)
    _task(client, admin_h, lead["id"], admin["id"], due_at=_at_ist_noon(today))
    _task(client, admin_h, lead["id"], admin["id"], due_at=_at_ist_noon(tomorrow))

    on_today = _tasks(client, admin_h, bucket="today", due_date=today.isoformat())
    assert on_today["total"] == 1
    assert on_today["items"][0]["due_at"] is not None
    assert _tasks(client, admin_h, bucket="upcoming", due_date=tomorrow.isoformat())["total"] == 1
    assert _tasks(client, admin_h, bucket="upcoming", due_date=today.isoformat())["total"] == 0


def test_status_filter(client, login):
    admin_h, admin = login("admin")
    lead = _lead(client, admin_h)
    task = _task(client, admin_h, lead["id"], admin["id"])
    _task(client, admin_h, lead["id"], admin["id"])
    r = client.patch(f"/api/v1/interactions/{task['id']}", headers=admin_h, json={"status": "inprogress"})
    assert r.status_code == 200, r.text

    assert _tasks(client, admin_h, bucket="upcoming", status="inprogress")["total"] == 1
    assert _tasks(client, admin_h, bucket="upcoming", status="todo")["total"] == 1


def test_contact_type_lead_means_not_converted(client, login):
    admin_h, admin = login("admin")
    lead = _lead(client, admin_h)  # never converted, so no linked contact
    _task(client, admin_h, lead["id"], admin["id"])

    assert _tasks(client, admin_h, bucket="upcoming", contact_type="lead")["total"] == 1
    assert _tasks(client, admin_h, bucket="upcoming", contact_type="consumer")["total"] == 0
    assert _tasks(client, admin_h, bucket="upcoming", contact_type="partner")["total"] == 0
