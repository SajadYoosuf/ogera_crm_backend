"""
Tenant isolation for GET /contacts/{id}/sales on a real PostgreSQL database.

Each tenant lives in its own schema; the JWT carries the tenant slug and
get_tenant_db sets search_path accordingly.  SQLite tests cannot prove this
because they don't support schemas — this file does.

Skipped unless TEST_POSTGRES_URL is set.  Point it at a THROWAWAY local database
whose name contains "test", e.g.:
    postgresql+psycopg://postgres:password@localhost:5432/ogera_crm_test

The test creates two schemas (cst_tenant_a, cst_tenant_b), seeds the minimum
data needed, runs the endpoint with each tenant's JWT, and verifies that
tenant B's employee cannot read tenant A's contacts or their sales.
"""
import os
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

PG_URL = os.getenv("TEST_POSTGRES_URL")
SCHEMAS = ("cst_tenant_a", "cst_tenant_b")
PASSWORD = "Passw0rd!"
MOBILE_APP = {"x-client-type": "mobile"}

pytestmark = pytest.mark.skipif(
    not PG_URL,
    reason="set TEST_POSTGRES_URL to a throwaway PostgreSQL database to run tenant isolation tests",
)


@pytest.fixture()
def pg(monkeypatch):
    """Two fresh schemas, one tenant each, one admin employee each."""
    import database
    from auth import get_password_hash
    from database import Base
    from models import EmployeeLookup, Employee, Role, Tenant
    from models.branch import Branch
    from models.contact import Contact
    from models.sale import Sale
    from models.sale_item import SaleItem

    engine = create_engine(PG_URL)
    assert "test" in engine.url.database.lower(), \
        "TEST_POSTGRES_URL must name a database with 'test' in its name"

    with engine.begin() as conn:
        for schema in SCHEMAS:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            conn.execute(text(f"CREATE SCHEMA {schema}"))
        conn.execute(text(
            "DROP TABLE IF EXISTS public.employee_tenant_map, public.employee_lookup, public.tenants CASCADE"
        ))
        # Create the public cross-tenant tables
        from models import EmployeeLookup as EL, Tenant as T
        for t in Base.metadata.sorted_tables:
            if t.schema == "public" or t.name in ("tenants", "employee_lookup", "employee_tenant_map"):
                t.create(bind=conn, checkfirst=True)
        # Create tenant-scoped tables in each schema
        for schema in SCHEMAS:
            Base.metadata.create_all(
                conn.execution_options(schema_translate_map={None: schema}),
                checkfirst=True,
            )

    digest = get_password_hash(PASSWORD)
    contacts_by_schema = {}
    with engine.begin() as conn:
        # Register tenants in public
        with Session(bind=conn) as db:
            db.add_all([
                Tenant(id=1, name="Tenant A", schema_name=SCHEMAS[0], status="active"),
                Tenant(id=2, name="Tenant B", schema_name=SCHEMAS[1], status="active"),
            ])
            db.flush()

        for tenant_id, schema, email, name in (
            (1, SCHEMAS[0], "a.admin@cst.example.com", "A Admin"),
            (2, SCHEMAS[1], "b.admin@cst.example.com", "B Admin"),
        ):
            with Session(bind=conn.execution_options(
                schema_translate_map={None: schema}
            )) as db:
                role = Role(slug="admin", name="Admin", see_all_records=True, permissions={})
                db.add(role)
                db.flush()
                branch = Branch(code="main", name="Main Branch", is_active=True)
                db.add(branch)
                db.flush()
                emp = Employee(
                    name=name, email=email, password_hash=digest, role_id=role.id,
                )
                db.add(emp)
                db.flush()

                # A contact and a sale — only in tenant A's schema
                if schema == SCHEMAS[0]:
                    contact = Contact(
                        contact_type="consumer",
                        name="Alpha Customer",
                        phone="8800000001",
                        phone_key="8800000001",
                        district="Calicut",
                        address="House 1",
                        assigned_to=emp.id,
                        created_by=emp.id,
                    )
                    db.add(contact)
                    db.flush()
                    sale = Sale(
                        sale_no="S-TENANT-001",
                        contact_id=contact.id,
                        branch_id=branch.id,
                        source="direct",
                        order_status="delivered",
                        subtotal=Decimal("1000.00"),
                        discount_total=Decimal("0"),
                        total_amount=Decimal("1000.00"),
                        created_by=emp.id,
                    )
                    db.add(sale)
                    db.flush()
                    db.add(SaleItem(
                        sale_id=sale.id, product_name="Tank",
                        quantity=Decimal("1"), unit_price=Decimal("1000.00"),
                        discount=Decimal("0"), line_total=Decimal("1000.00"),
                    ))
                    contacts_by_schema[schema] = (contact.id, emp.id)
                else:
                    contacts_by_schema[schema] = (None, emp.id)

                db.commit()

            with Session(bind=conn) as db:
                db.add(EmployeeLookup(email=email, tenant_id=tenant_id))
                db.commit()

    # Patch the app's engine to use the test PG database
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", lambda: Session(bind=engine))

    import main
    return {
        "app": main.app,
        "engine": engine,
        "contact_a_id": contacts_by_schema[SCHEMAS[0]][0],
        "email_a": "a.admin@cst.example.com",
        "email_b": "b.admin@cst.example.com",
    }


def _login(client, email):
    r = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": PASSWORD},
        headers=MOBILE_APP,
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_tenant_b_employee_cannot_read_tenant_a_contact_sales(pg):
    """Tenant B's JWT has search_path = cst_tenant_b.
    Contact and sale live in cst_tenant_a — the endpoint must return 404."""
    client = TestClient(pg["app"])
    headers_b = _login(client, pg["email_b"])
    contact_a_id = pg["contact_a_id"]

    r = client.get(f"/api/v1/contacts/{contact_a_id}/sales", headers=headers_b)
    # cst_tenant_b has no row with that id — must be 404, not 200 with tenant A's data
    assert r.status_code == 404, (
        f"Expected 404 (contact not in tenant B), got {r.status_code}: {r.text}"
    )


def test_tenant_a_employee_can_read_their_own_contact_sales(pg):
    """Control: tenant A's admin can read tenant A's contact sales just fine."""
    client = TestClient(pg["app"])
    headers_a = _login(client, pg["email_a"])
    contact_a_id = pg["contact_a_id"]

    r = client.get(f"/api/v1/contacts/{contact_a_id}/sales", headers=headers_a)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["summary"]["total_count"] == 1
    assert body["items"][0]["sale_no"] == "S-TENANT-001"
