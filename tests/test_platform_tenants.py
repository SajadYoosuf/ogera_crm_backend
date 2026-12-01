"""Platform owner sign-in and POST /platform/tenants (runs on SQLite; no schemas there)."""
import pytest

from auth import get_password_hash
from database import SessionLocal
from models import EmployeeLookup, PlatformAdmin, Tenant, TenantProfile
from seed_data import MOBILE_APP, PASSWORD, email_of
from services.tenant_provisioning import schema_name_for

URL = "/api/v1/platform/tenants"
LOGIN = "/api/v1/platform/auth/login"
OWNER_EMAIL = "ogera.owner@example.com"
OWNER_PASSWORD = "Ogera-owner-2026"


@pytest.fixture()
def platform_admin():
    with SessionLocal() as db:
        db.add(PlatformAdmin(email=OWNER_EMAIL, name="Ogera Owner",
                             password_hash=get_password_hash(OWNER_PASSWORD), is_active=True))
        db.commit()


@pytest.fixture()
def platform_headers(client, platform_admin):
    response = client.post(LOGIN, json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _body(**overrides):
    body = {
        "name": "Acme Corp",
        "category": "Water tanks & plumbing",
        "owner_name": "Acme Owner",
        "owner_email": "owner@acme.example",
        "owner_password": "Acme2026",
        "owner_phone": "+91 98765 43210",
    }
    body.update(overrides)
    return body


def test_schema_name_for_makes_safe_names():
    assert schema_name_for("Acme Corp!") == "acme_corp"
    assert schema_name_for("  Ventino   Tanks ") == "ventino_tanks"
    assert schema_name_for("2 Brothers") == "co_2_brothers"
    assert schema_name_for("public") == "co_public"
    assert schema_name_for("pg_catalog") == "co_pg_catalog"


def test_schema_name_for_rejects_symbols_only():
    with pytest.raises(ValueError):
        schema_name_for("!!! ???")


def test_page_is_served_as_html(client):
    response = client.get(URL)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert 'id="login-form"' in response.text
    assert 'id="tenant-form"' in response.text
    assert response.headers["cache-control"] == "no-store"


def test_login_with_right_password_returns_platform_token(client, platform_admin):
    response = client.post(LOGIN, json={"email": OWNER_EMAIL.upper(), "password": OWNER_PASSWORD})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["name"] == "Ogera Owner"
    assert body["expires_in"] > 0


def test_login_wrong_password_or_unknown_email_is_401(client, platform_admin):
    assert client.post(LOGIN, json={"email": OWNER_EMAIL, "password": "nope-nope-1"}).status_code == 401
    assert client.post(LOGIN, json={"email": "nobody@example.com", "password": OWNER_PASSWORD}).status_code == 401


def test_inactive_platform_admin_cannot_log_in(client, platform_admin):
    with SessionLocal() as db:
        db.query(PlatformAdmin).filter(PlatformAdmin.email == OWNER_EMAIL).update({"is_active": False})
        db.commit()
    assert client.post(LOGIN, json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD}).status_code == 401


def test_create_without_token_is_401(client, platform_admin):
    assert client.post(URL, json=_body()).status_code == 401
    assert client.post(URL, json=_body(), headers={"Authorization": "Bearer nonsense"}).status_code == 401


def test_company_employee_token_cannot_create_companies(client):
    # A company admin signs in normally and gets an employee token. It must not open platform routes.
    login = client.post("/api/v1/auth/login", json={"email": email_of("admin"), "password": PASSWORD}, headers=MOBILE_APP)
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.post(URL, json=_body(), headers=headers).status_code == 401


def test_platform_token_cannot_use_company_routes(client, platform_headers):
    response = client.get("/api/v1/employees", headers=platform_headers)
    assert response.status_code == 401


def test_creates_company_and_owner_who_can_log_in(client, platform_headers):
    response = client.post(URL, json=_body(), headers=platform_headers)
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["schema_name"] == "acme_corp"
    assert data["category"] == "Water tanks & plumbing"
    assert data["owner_phone"] == "9876543210"
    assert "Acme2026" not in response.text

    with SessionLocal() as db:
        tenant = db.query(Tenant).filter(Tenant.schema_name == "acme_corp").one()
        assert tenant.name == "Acme Corp"
        assert db.get(TenantProfile, tenant.id).category == "Water tanks & plumbing"
        assert db.get(EmployeeLookup, "owner@acme.example").tenant_id == tenant.id

    login = client.post("/api/v1/auth/login", json={"email": "owner@acme.example", "password": "Acme2026"})
    assert login.status_code == 200, login.text
    assert login.json()["employee"]["role_slug"] == "admin"


def test_duplicate_company_name_is_409(client, platform_headers):
    # The test seed already has a company called "Test Company".
    response = client.post(URL, json=_body(name="test company", owner_email="new@acme.example"), headers=platform_headers)
    assert response.status_code == 409
    assert "company" in response.json()["detail"].lower()


def test_owner_email_already_in_use_is_409(client, platform_headers):
    response = client.post(URL, json=_body(name="Brand New Co", owner_email=email_of("admin")), headers=platform_headers)
    assert response.status_code == 409
    assert "email" in response.json()["detail"].lower()


def test_weak_owner_password_is_422(client, platform_headers):
    response = client.post(URL, json=_body(owner_password="abcdefgh"), headers=platform_headers)
    assert response.status_code == 422
    assert "letter and one digit" in response.json()["detail"]


def test_name_made_of_symbols_is_422(client, platform_headers):
    response = client.post(URL, json=_body(name="!!!", owner_email="sym@acme.example"), headers=platform_headers)
    assert response.status_code == 422


def test_optional_phone_may_be_left_out(client, platform_headers):
    body = _body(name="No Phone Ltd", owner_email="nophone@acme.example")
    del body["owner_phone"]
    response = client.post(URL, json=body, headers=platform_headers)
    assert response.status_code == 201, response.text
    assert response.json()["owner_phone"] is None
