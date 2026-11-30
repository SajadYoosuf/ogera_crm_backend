"""Contact activity rules: who may log, plan, complete, reschedule, reassign, delete and move stages.

Also the visibility rule: a staff member sees a contact while they hold an open task on it.

Staff = sales executives (anu, raj, sam); heads = admin (and manager). Runs on the in-memory SQLite app
from conftest.py.
"""
import datetime

import pytest

from conftest import SessionLocal
from models import LeadSource, Notification, PipelineStage
from models.interaction import Interaction
from models.lead_stage import LeadStage
from models.record_log import RecordLog
from seed_data import MOBILE_APP, PASSWORD, email_of


@pytest.fixture()
def login(client):
    """login("anu") -> (Authorization headers, employee json). Works whether the app serves its routes
    under /api/v1 or at the root; the detected prefix is kept in API for the URLs below."""
    global API

    def _login(key: str):
        global API
        body = {"email": email_of(key), "password": PASSWORD}
        for prefix in ("/api/v1", ""):
            response = client.post(f"{prefix}/auth/login", json=body, headers=MOBILE_APP)
            if response.status_code != 404:
                API = prefix
                break
        assert response.status_code == 200, response.text
        data = response.json()
        return {"Authorization": f"Bearer {data['access_token']}"}, data["employee"]

    return _login

FUTURE = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=2)).isoformat()
API = "/api/v1"  # set by the login fixture: the app may serve its routes without this prefix
_PHONES = iter(f"97{n:08d}" for n in range(10_000_000, 99_999_999))


@pytest.fixture(autouse=True)
def _consumer_stages(app):
    """Make sure the consumer stages these tests move between exist (the seed may already add some)."""
    wanted = [("first_call", "First call", 1), ("lost", "Lost", 2), ("inactive", "Inactive", 3)]
    with SessionLocal() as db:
        for slug, name, order in wanted:
            if db.query(PipelineStage).filter_by(slug=slug, contact_type="consumer").first() is None:
                db.add(PipelineStage(name=name, slug=slug, contact_type="consumer", order=order, is_active=1))
        db.commit()


def _stage(slug: str) -> int:
    with SessionLocal() as db:
        return db.query(PipelineStage).filter_by(slug=slug, contact_type="consumer").one().id


def _source_id(slug: str) -> int:
    with SessionLocal() as db:
        return db.query(LeadSource).filter_by(slug=slug).one().id


def _contact(client, admin_h, assigned_to: int | None):
    body = {
        "contact_type": "consumer", "name": "Ravi", "phone": next(_PHONES),
        "district": "Malappuram", "address": "Test address", "lead_source_id": _source_id("website"),
    }
    if assigned_to is not None:
        body["assigned_to"] = assigned_to
    r = client.post(f"{API}/contacts", json=body, headers=admin_h)
    assert r.status_code in (200, 201), r.text
    return r.json()


def _log(client, headers, contact_id, notes="Called"):
    return client.post(
        f"{API}/contacts/{contact_id}/interactions/log",
        json={"activity_type": "phone_call", "notes": notes}, headers=headers,
    )


def _task(client, headers, contact_id, assigned_to, title="Call back"):
    return client.post(
        f"{API}/contacts/{contact_id}/interactions/task",
        json={"activity_type": "phone_call", "title": title, "due_at": FUTURE, "assigned_to": assigned_to},
        headers=headers,
    )


def _contact_ids_in_list(client, headers) -> set[int]:
    return {c["id"] for c in client.get(f"{API}/contacts?limit=100", headers=headers).json()["items"]}


# ── Logging and timeline ─────────────────────────────────────────────────────

def test_assignee_can_log_and_read_timeline(client, login):
    admin_h, _ = login("admin")
    anu_h, anu = login("anu")
    c = _contact(client, admin_h, assigned_to=anu["id"])

    assert _log(client, anu_h, c["id"]).status_code == 201
    r = client.get(f"{API}/contacts/{c['id']}/timeline", headers=anu_h)
    assert r.status_code == 200
    assert "activity_logged" in [row["action"] for row in r.json()]


def test_unrelated_staff_cannot_log_read_or_see_the_timeline(client, login):
    admin_h, _ = login("admin")
    _, anu = login("anu")
    sam_h, _ = login("sam")
    c = _contact(client, admin_h, assigned_to=anu["id"])

    assert _log(client, sam_h, c["id"]).status_code == 403
    assert client.get(f"{API}/contacts/{c['id']}/interactions", headers=sam_h).status_code == 403
    assert client.get(f"{API}/contacts/{c['id']}/timeline", headers=sam_h).status_code == 403


def test_head_can_log_on_any_contact(client, login):
    admin_h, _ = login("admin")
    _, raj = login("raj")
    c = _contact(client, admin_h, assigned_to=raj["id"])
    assert _log(client, admin_h, c["id"]).status_code == 201


def test_interactions_list_filters_by_kind(client, login):
    admin_h, _ = login("admin")
    _, anu = login("anu")
    c = _contact(client, admin_h, assigned_to=anu["id"])
    _log(client, admin_h, c["id"])
    _task(client, admin_h, c["id"], anu["id"])

    tasks = client.get(f"{API}/contacts/{c['id']}/interactions?kind=task", headers=admin_h).json()
    logs = client.get(f"{API}/contacts/{c['id']}/interactions?kind=log", headers=admin_h).json()
    assert [t["kind"] for t in tasks] == ["task"]
    assert [l["kind"] for l in logs] == ["log"]


# ── Planning tasks ───────────────────────────────────────────────────────────

def test_staff_can_only_schedule_tasks_for_themselves(client, login):
    admin_h, _ = login("admin")
    anu_h, anu = login("anu")
    _, raj = login("raj")
    c = _contact(client, admin_h, assigned_to=anu["id"])

    assert _task(client, anu_h, c["id"], raj["id"]).status_code == 403
    assert _task(client, anu_h, c["id"], anu["id"]).status_code == 201


def test_head_can_assign_a_task_to_someone_else(client, login):
    admin_h, _ = login("admin")
    _, raj = login("raj")
    c = _contact(client, admin_h, assigned_to=raj["id"])
    assert _task(client, admin_h, c["id"], raj["id"]).status_code == 201


# ── Completing tasks ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("outcome", ["done", "not_now", "no_answer"])
def test_completing_a_task_with_an_outcome_writes_a_matching_log(client, login, outcome):
    admin_h, _ = login("admin")
    anu_h, anu = login("anu")
    c = _contact(client, admin_h, assigned_to=anu["id"])
    task = _task(client, anu_h, c["id"], anu["id"]).json()

    r = client.patch(f"{API}/contact-interactions/{task['id']}",
                     json={"status": "completed", "outcome": outcome}, headers=anu_h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "completed"

    with SessionLocal() as db:
        logs = db.query(Interaction).filter_by(entity_type="contact", entity_id=c["id"], kind="log", parent_task_id=task["id"]).all()
        assert len(logs) == 1 and logs[0].outcome == outcome


def test_completing_without_an_outcome_is_refused(client, login):
    admin_h, _ = login("admin")
    anu_h, anu = login("anu")
    c = _contact(client, admin_h, assigned_to=anu["id"])
    task = _task(client, anu_h, c["id"], anu["id"]).json()
    r = client.patch(f"{API}/contact-interactions/{task['id']}", json={"status": "completed"}, headers=anu_h)
    assert r.status_code == 422


def test_an_unrelated_employee_cannot_complete_someone_elses_task(client, login):
    admin_h, _ = login("admin")
    _, anu = login("anu")
    sam_h, _ = login("sam")
    c = _contact(client, admin_h, assigned_to=anu["id"])
    task = _task(client, admin_h, c["id"], anu["id"]).json()
    r = client.patch(f"{API}/contact-interactions/{task['id']}",
                     json={"status": "completed", "outcome": "done"}, headers=sam_h)
    assert r.status_code == 403


# ── Reschedule: assignee, creator, heads ─────────────────────────────────────

def test_assignee_can_reschedule(client, login):
    admin_h, _ = login("admin")
    _, anu = login("anu")
    raj_h, raj = login("raj")
    c = _contact(client, admin_h, assigned_to=raj["id"])
    task = _task(client, admin_h, c["id"], raj["id"]).json()
    r = client.patch(f"{API}/contacts/{c['id']}/interactions/{task['id']}/reschedule",
                     json={"due_at": FUTURE}, headers=raj_h)
    assert r.status_code == 200, r.text


def test_creator_can_reschedule_a_task_reassigned_to_someone_else(client, login):
    admin_h, _ = login("admin")
    anu_h, anu = login("anu")
    _, raj = login("raj")
    c = _contact(client, admin_h, assigned_to=anu["id"])
    task = _task(client, anu_h, c["id"], anu["id"]).json()
    assert client.patch(f"{API}/contacts/{c['id']}/interactions/{task['id']}/reassign",
                        json={"assigned_to": raj["id"]}, headers=admin_h).status_code == 200

    r = client.patch(f"{API}/contacts/{c['id']}/interactions/{task['id']}/reschedule",
                     json={"due_at": FUTURE}, headers=anu_h)
    assert r.status_code == 200, r.text


def test_head_can_reschedule_any_task(client, login):
    admin_h, _ = login("admin")
    _, anu = login("anu")
    c = _contact(client, admin_h, assigned_to=anu["id"])
    task = _task(client, admin_h, c["id"], anu["id"]).json()
    r = client.patch(f"{API}/contacts/{c['id']}/interactions/{task['id']}/reschedule",
                     json={"due_at": FUTURE}, headers=admin_h)
    assert r.status_code == 200


def test_unrelated_staff_cannot_reschedule(client, login):
    admin_h, _ = login("admin")
    _, anu = login("anu")
    sam_h, _ = login("sam")
    c = _contact(client, admin_h, assigned_to=anu["id"])
    task = _task(client, admin_h, c["id"], anu["id"]).json()
    r = client.patch(f"{API}/contacts/{c['id']}/interactions/{task['id']}/reschedule",
                     json={"due_at": FUTURE}, headers=sam_h)
    assert r.status_code == 403


# ── Reassign and delete: heads only ──────────────────────────────────────────

def test_staff_cannot_reassign_and_the_new_assignee_is_notified_by_a_head(client, login):
    admin_h, _ = login("admin")
    anu_h, anu = login("anu")
    _, raj = login("raj")
    c = _contact(client, admin_h, assigned_to=anu["id"])
    task = _task(client, anu_h, c["id"], anu["id"]).json()

    url = f"{API}/contacts/{c['id']}/interactions/{task['id']}/reassign"
    assert client.patch(url, json={"assigned_to": raj["id"]}, headers=anu_h).status_code == 403

    assert client.patch(url, json={"assigned_to": raj["id"]}, headers=admin_h).status_code == 200
    with SessionLocal() as db:
        notified = db.query(Notification).filter_by(recipient_id=raj["id"], entity_id=c["id"]).all()
        assert any(n.type == "followup_assigned" for n in notified)


def test_only_heads_can_delete_a_contact_interaction(client, login):
    admin_h, _ = login("admin")
    anu_h, anu = login("anu")
    c = _contact(client, admin_h, assigned_to=anu["id"])
    task = _task(client, anu_h, c["id"], anu["id"]).json()
    url = f"{API}/contacts/{c['id']}/interactions/{task['id']}"

    assert client.delete(url, headers=anu_h).status_code == 403
    assert client.delete(url, headers=admin_h).status_code == 204


# ── Stage changes ────────────────────────────────────────────────────────────

def test_stage_change_writes_lead_stage_log_and_record_log(client, login):
    admin_h, _ = login("admin")
    anu_h, anu = login("anu")
    c = _contact(client, admin_h, assigned_to=anu["id"])

    r = client.post(f"{API}/contacts/{c['id']}/stage", json={"stage_id": _stage("first_call")}, headers=anu_h)
    assert r.status_code == 201, r.text
    assert client.get(f"{API}/contacts/{c['id']}/stage", headers=anu_h).json()["stage_slug"] == "first_call"

    with SessionLocal() as db:
        assert db.query(LeadStage).filter_by(contact_id=c["id"]).count() == 1
        assert db.query(RecordLog).filter_by(entity_type="contact", entity_id=c["id"], action="stage_changed").count() == 1


@pytest.mark.parametrize("slug", ["lost", "inactive"])
def test_lost_and_inactive_need_a_reason(client, login, slug):
    admin_h, _ = login("admin")
    anu_h, anu = login("anu")
    c = _contact(client, admin_h, assigned_to=anu["id"])
    url = f"{API}/contacts/{c['id']}/stage"

    assert client.post(url, json={"stage_id": _stage(slug)}, headers=anu_h).status_code == 422
    assert client.post(url, json={"stage_id": _stage(slug), "loss_reason": "Not interested"}, headers=anu_h).status_code == 201


def test_unrelated_staff_cannot_move_a_stage(client, login):
    admin_h, _ = login("admin")
    _, anu = login("anu")
    sam_h, _ = login("sam")
    c = _contact(client, admin_h, assigned_to=anu["id"])
    assert client.post(f"{API}/contacts/{c['id']}/stage", json={"stage_id": _stage("first_call")}, headers=sam_h).status_code == 403


# ── Visibility: an open task puts the contact in the assignee's list ─────────

def test_open_task_puts_a_contact_in_the_assignees_list_until_completed(client, login):
    admin_h, _ = login("admin")
    sam_h, sam = login("sam")
    _, raj = login("raj")
    c = _contact(client, admin_h, assigned_to=raj["id"])

    assert c["id"] not in _contact_ids_in_list(client, sam_h)
    assert _log(client, sam_h, c["id"]).status_code == 403

    task = _task(client, admin_h, c["id"], sam["id"]).json()
    assert c["id"] in _contact_ids_in_list(client, sam_h)
    assert _log(client, sam_h, c["id"]).status_code == 201

    assert client.patch(f"{API}/contact-interactions/{task['id']}",
                        json={"status": "completed", "outcome": "done"}, headers=sam_h).status_code == 200
    assert c["id"] not in _contact_ids_in_list(client, sam_h)
    assert _log(client, sam_h, c["id"]).status_code == 403


def test_a_task_on_one_contact_does_not_open_another(client, login):
    admin_h, _ = login("admin")
    sam_h, sam = login("sam")
    _, raj = login("raj")
    with_task = _contact(client, admin_h, assigned_to=raj["id"])
    without_task = _contact(client, admin_h, assigned_to=raj["id"])
    _task(client, admin_h, with_task["id"], sam["id"])

    ids = _contact_ids_in_list(client, sam_h)
    assert with_task["id"] in ids
    assert without_task["id"] not in ids
