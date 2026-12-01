"""Settings → Branches: admin and manager add, rename, turn off and delete branches. Runs on SQLite."""
from database import SessionLocal
from models import Employee
from seed_data import MOBILE_APP, PASSWORD, email_of

API = "/api/v1/api/v1"


def _login(client, key):
    """Signs in through the API v1 routes and returns the Authorization headers."""
    response = client.post(f"{API}/auth/login", json={"email": email_of(key), "password": PASSWORD}, headers=MOBILE_APP)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, response.json()["employee"]


def _add(client, headers, name):
    response = client.post(f"{API}/branches", json={"name": name}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_head_adds_renames_and_turns_off_a_branch(client, login):
    admin, _ = _login(client, "admin")
    branch = _add(client, admin, "Kochi Office")
    assert branch["code"] == "kochi_office"
    listed = client.get(f"{API}/branches/all", headers=admin).json()
    assert any(b["id"] == branch["id"] for b in listed)

    renamed = client.patch(f"{API}/branches/{branch['id']}", json={"name": "Kochi Main"}, headers=admin)
    assert renamed.status_code == 200 and renamed.json()["name"] == "Kochi Main"
    assert renamed.json()["code"] == "kochi_office"

    off = client.patch(f"{API}/branches/{branch['id']}", json={"is_active": False}, headers=admin)
    assert off.status_code == 200 and off.json()["is_active"] is False
    active_ids = [b["id"] for b in client.get(f"{API}/branches", headers=admin).json()]
    assert branch["id"] not in active_ids


def test_duplicate_branch_name_is_409(client, login):
    admin, _ = _login(client, "admin")
    _add(client, admin, "Perinthalmanna Hub")
    response = client.post(f"{API}/branches", json={"name": "perinthalmanna hub"}, headers=admin)
    assert response.status_code == 409


def test_unused_branch_can_be_deleted_but_used_one_cannot(client, login):
    admin, _ = _login(client, "admin")
    unused = _add(client, admin, "Spare Branch")
    assert client.delete(f"{API}/branches/{unused['id']}", headers=admin).status_code == 204

    used = _add(client, admin, "Busy Branch")
    with SessionLocal() as db:
        employee = db.query(Employee).filter(Employee.email == email_of("anu")).one()
        original = employee.branch_id
        employee.branch_id = used["id"]
        db.commit()
    try:
        response = client.delete(f"{API}/branches/{used['id']}", headers=admin)
        assert response.status_code == 409, response.text
    finally:
        with SessionLocal() as db:
            db.query(Employee).filter(Employee.email == email_of("anu")).update({"branch_id": original})
            db.commit()
