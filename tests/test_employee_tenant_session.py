"""Employee routes run in the tenant session, and the login lookup moves with the employee.

Runs on the SQLite test database. Login finds the tenant through public.employee_tenant_map, so every
create, delete and email change must write that row in the same transaction as the employee row.
"""
import pytest
from fastapi.testclient import TestClient

from database import SessionLocal
from models import EmployeeLookup
from routes import employees as emp_routes
from seed_data import MOBILE_APP, PASSWORD, email_of


@pytest.fixture()
def no_mail(monkeypatch):
    monkeypatch.setattr(emp_routes, "send_employee_credentials",
                        lambda *a, **k: {"sent": True, "message": ""})
    monkeypatch.setattr(emp_routes, "send_password_changed_notice",
                        lambda *a, **k: {"sent": True, "message": ""})


def _lookup_row(email: str):
    with SessionLocal() as db:
        return db.get(EmployeeLookup, email)


def _create_sales_exec(client, headers, email: str) -> dict:
    resp = client.post("/api/v1/employees", json={
        "name": "New Hire",
        "email": email,
        "password": "Newhire1",
        "role": "sales_executive",
        "phone": "9000000050",
    }, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_employee_routes_depend_on_the_tenant_session_not_get_db():
    from database import get_db
    from routes.employees import router

    for route in router.routes:
        calls = [dep.call for dep in route.dependant.dependencies]
        assert get_db not in calls, f"{route.path} uses get_db (no tenant search_path)"


def test_created_employee_gets_a_login_lookup_row_and_can_log_in(client, login, no_mail):
    headers, _ = login("admin")
    _create_sales_exec(client, headers, "new.hire@example.com")

    row = _lookup_row("new.hire@example.com")
    assert row is not None and row.tenant_id == 1

    resp = client.post("/api/v1/auth/login",
                       json={"email": "new.hire@example.com", "password": "Newhire1"},
                       headers=MOBILE_APP)
    assert resp.status_code == 200, resp.text


def test_create_refuses_email_already_used_by_another_tenant(client, login, no_mail):
    headers, _ = login("admin")
    with SessionLocal() as db:
        db.add(EmployeeLookup(email="taken.elsewhere@example.com", tenant_id=99))
        db.commit()

    resp = client.post("/api/v1/employees", json={
        "name": "Clash",
        "email": "Taken.Elsewhere@example.com",
        "password": "Newhire1",
        "role": "sales_executive",
    }, headers=headers)
    assert resp.status_code == 409
    assert resp.json()["detail"] == emp_routes.DUPLICATE_EMAIL


def test_soft_delete_removes_the_login_lookup_row(client, login, no_mail):
    headers, _ = login("admin")
    created = _create_sales_exec(client, headers, "to.delete@example.com")
    assert _lookup_row("to.delete@example.com") is not None

    assert client.delete(f"/api/v1/employees/{created['id']}", headers=headers).status_code == 204

    assert _lookup_row("to.delete@example.com") is None
    resp = client.post("/api/v1/auth/login",
                       json={"email": "to.delete@example.com", "password": "Newhire1"},
                       headers=MOBILE_APP)
    assert resp.status_code != 200


def test_soft_delete_keeps_email_reserved_inside_the_tenant(client, login, no_mail):
    headers, _ = login("admin")
    created = _create_sales_exec(client, headers, "reserved@example.com")
    assert client.delete(f"/api/v1/employees/{created['id']}", headers=headers).status_code == 204

    again = client.post("/api/v1/employees", json={
        "name": "Again",
        "email": "reserved@example.com",
        "password": "Newhire1",
        "role": "sales_executive",
    }, headers=headers)
    assert again.status_code == 409


def test_failed_email_change_leaves_employee_and_login_unchanged(client, login, monkeypatch):
    headers, _ = login("admin")
    target = client.get("/api/v1/employees", headers=headers, params={"search": "anu@"}).json()["items"][0]
    old_email = email_of("anu")

    real_commit = emp_routes._commit

    def fail_after_writes(db):
        db.flush()
        raise RuntimeError("simulated commit failure")

    monkeypatch.setattr(emp_routes, "_commit", fail_after_writes)
    failing = TestClient(client.app, raise_server_exceptions=False)
    resp = failing.put(f"/api/v1/employees/{target['id']}",
                       json={"email": "moved.anu@example.com"}, headers=headers)
    assert resp.status_code == 500

    monkeypatch.setattr(emp_routes, "_commit", real_commit)
    assert _lookup_row(old_email) is not None
    assert _lookup_row("moved.anu@example.com") is None
    assert client.get(f"/api/v1/employees/{target['id']}", headers=headers).json()["email"] == old_email


def test_email_change_moves_the_lookup_row_in_the_same_request(client, login, no_mail):
    headers, _ = login("admin")
    target = client.get("/api/v1/employees", headers=headers, params={"search": "raj@"}).json()["items"][0]

    resp = client.put(f"/api/v1/employees/{target['id']}",
                      json={"email": "raj.new@example.com"}, headers=headers)
    assert resp.status_code == 200, resp.text
    assert _lookup_row(email_of("raj")) is None
    assert _lookup_row("raj.new@example.com").tenant_id == 1
