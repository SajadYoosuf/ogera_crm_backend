"""Tenant isolation for the employee module on a real PostgreSQL database.

The SQLite suite maps the `public` schema to nothing, so it cannot show that a query reads the wrong
tenant. This test runs the real routes against PostgreSQL, with two tenant schemas side by side.

Skipped unless TEST_POSTGRES_URL is set. Point it at a THROWAWAY local database whose name contains
"test", for example postgresql+psycopg://postgres:<password>@localhost:5432/ogera_crm_test.
The test drops and recreates two schemas (iso_tenant_a, iso_tenant_b) and the public tenant tables.
It never reads .env and never connects to the live database.
"""
import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

PG_URL = os.getenv("TEST_POSTGRES_URL")
SCHEMAS = ("iso_tenant_a", "iso_tenant_b")
PASSWORD = "Passw0rd!"
MOBILE_APP = {"x-client-type": "mobile"}

pytestmark = pytest.mark.skipif(not PG_URL, reason="set TEST_POSTGRES_URL to a throwaway PostgreSQL database")


@pytest.fixture()
def pg(monkeypatch):
    import database
    from auth import get_password_hash
    from database import Base
    from models import EmployeeLookup, Employee, Role, Tenant

    engine = create_engine(PG_URL)
    assert "test" in engine.url.database.lower(), "TEST_POSTGRES_URL must name a database with 'test' in its name"

    with engine.begin() as conn:
        for schema in SCHEMAS:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            conn.execute(text(f"CREATE SCHEMA {schema}"))
        conn.execute(text("DROP TABLE IF EXISTS public.employee_tenant_map, public.tenants CASCADE"))
        for schema in SCHEMAS:
            Base.metadata.create_all(conn.execution_options(schema_translate_map={None: schema}))

        digest = get_password_hash(PASSWORD)
        with Session(bind=conn) as db:
            db.add_all([
                Tenant(id=1, name="Tenant A", schema_name=SCHEMAS[0], status="active"),
                Tenant(id=2, name="Tenant B", schema_name=SCHEMAS[1], status="active"),
            ])
            db.flush()
        for tenant_id, schema, staff in (
            (1, SCHEMAS[0], [("a.admin@example.com", "A Admin", "admin"), ("a.sales@example.com", "A Sales", "sales_executive")]),
            (2, SCHEMAS[1], [("b.admin@example.com", "B Admin", "admin")]),
        ):
            with Session(bind=conn.execution_options(schema_translate_map={None: schema})) as db:
                roles = {slug: Role(slug=slug, name=slug, see_all_records=True) for slug in ("admin", "sales_executive")}
                db.add_all(roles.values())
                db.flush()
                for email, name, slug in staff:
                    db.add(Employee(name=name, email=email, password_hash=digest, role_id=roles[slug].id))
                db.flush()
            with Session(bind=conn) as db:
                for email, _, _ in staff:
                    db.add(EmployeeLookup(email=email, tenant_id=tenant_id))

    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "DATABASE_URL", PG_URL)
    yield engine

    with engine.begin() as conn:
        for schema in SCHEMAS:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        conn.execute(text("DROP TABLE IF EXISTS public.employee_tenant_map, public.tenants CASCADE"))
    engine.dispose()


def _login(client, email: str):
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD}, headers=MOBILE_APP)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["employee"]


def test_list_shows_only_the_callers_tenant(pg):
    import main
    client = TestClient(main.app)
    headers_a, _ = _login(client, "a.admin@example.com")

    resp = client.get("/api/v1/employees", headers=headers_a)
    assert resp.status_code == 200, resp.text
    emails = {item["email"] for item in resp.json()["items"]}
    assert emails == {"a.admin@example.com", "a.sales@example.com"}


def test_detail_of_another_tenants_employee_is_not_found(pg):
    import main
    client = TestClient(main.app)
    headers_a, _ = _login(client, "a.admin@example.com")
    _, b_admin = _login(client, "b.admin@example.com")

    resp = client.get(f"/api/v1/employees/{b_admin['id']}", headers=headers_a)
    assert resp.status_code == 404


def test_create_writes_into_own_tenant_and_refuses_another_tenants_email(pg):
    import main
    client = TestClient(main.app)
    headers_a, _ = _login(client, "a.admin@example.com")

    created = client.post("/api/v1/employees", json={
        "name": "New A", "email": "new.a@example.com", "password": "Newhire1",
        "role": "sales_executive",
    }, headers=headers_a)
    assert created.status_code == 201, created.text

    _, new_employee = _login(client, "new.a@example.com")
    assert new_employee["email"] == "new.a@example.com"

    clash = client.post("/api/v1/employees", json={
        "name": "Clash", "email": "b.admin@example.com", "password": "Newhire1",
        "role": "sales_executive",
    }, headers=headers_a)
    assert clash.status_code == 409
