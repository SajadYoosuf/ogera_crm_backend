"""
Sales register list (GET /api/v1/sales): who sees what, filters, search, money fields, sorting and paging.

Runs the real app on SQLite (tests/conftest.py). Sales are inserted directly because the create route
is not built yet. Contacts are created through the API, as the products tests do.
"""

import datetime
import itertools
from decimal import Decimal

import pytest
from sqlalchemy import select

from database import SessionLocal
from models import Employee
from models.branch import Branch
from models.sale import Sale
from models.sale_item import SaleItem
from models.sale_payment import SalePayment

_PHONES = (f"97{n:08d}" for n in itertools.count(10_000_000))
URL = "/api/v1/sales"


@pytest.fixture(autouse=True)
def _no_leftover_overrides(app):
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


def _contact(client, headers, lead_source_id, owner_id, name):
    phone = next(_PHONES)
    body = {
        "contact_type": "consumer", "name": name, "phone": phone, "district": "Calicut",
        "address": "House 1", "lead_source_id": lead_source_id("meta"),
        "consumer_profile": {"house_stage": "ready"}, "assigned_to": owner_id,
    }
    response = client.post("/api/v1/contacts", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["id"], phone


def _sale(db, *, no, contact_id, branch_id, created_by, total, source, status, sold_at, lines, paid=()):
    sale = Sale(
        sale_no=no, contact_id=contact_id, branch_id=branch_id, source=source, order_status=status,
        subtotal=Decimal(total), discount_total=Decimal("0"), total_amount=Decimal(total),
        sold_at=sold_at, created_by=created_by,
    )
    db.add(sale)
    db.flush()
    for name, qty, price in lines:
        db.add(SaleItem(
            sale_id=sale.id, product_name=name, quantity=Decimal(qty), unit_price=Decimal(price),
            discount=Decimal("0"), line_total=Decimal(qty) * Decimal(price),
        ))
    for amount in paid:
        db.add(SalePayment(sale_id=sale.id, amount=Decimal(amount), method="cash", recorded_by=created_by))
    db.flush()
    return sale.id


@pytest.fixture()
def world(client, login, lead_source_id):
    """Two branches, admin, and two staff in Malappuram. Four sales across two branches and two creators."""
    admin_headers, admin = login("admin")
    anu_headers, anu = login("anu")
    raj_headers, raj = login("raj")
    asha_id, asha_phone = _contact(client, admin_headers, lead_source_id, admin["id"], "Asha Nair")
    binu_id, _ = _contact(client, admin_headers, lead_source_id, admin["id"], "Binu Thomas")
    chandran_id, chandran_phone = _contact(client, admin_headers, lead_source_id, admin["id"], "Chandran K")

    with SessionLocal() as db:
        branches = {b.code: b.id for b in db.scalars(select(Branch))}
        malappuram, perinthalmanna = branches["malappuram"], branches["perinthalmanna"]
        db.get(Employee, anu["id"]).branch_id = malappuram
        db.get(Employee, raj["id"]).branch_id = malappuram
        ids = {}
        ids["S1"] = _sale(
            db, no="S-2026-M-001", contact_id=asha_id, branch_id=malappuram, created_by=anu["id"],
            total="1000.00", source="direct", status="delivered", sold_at=datetime.datetime(2026, 11, 1, 10),
            lines=[("Steel Tank", "1", "800.00"), ("Stand", "2", "50.00"), ("Cover", "1", "100.00")],
            paid=["1000.00"],
        )
        ids["S2"] = _sale(
            db, no="S-2026-M-002", contact_id=binu_id, branch_id=malappuram, created_by=anu["id"],
            total="500.00", source="pipeline", status="placed", sold_at=datetime.datetime(2026, 11, 5, 10),
            lines=[("Water Filter", "1", "500.00")],
        )
        ids["S3"] = _sale(
            db, no="S-2026-M-003", contact_id=chandran_id, branch_id=malappuram, created_by=raj["id"],
            total="2000.00", source="direct", status="confirmed", sold_at=datetime.datetime(2026, 11, 10, 10),
            lines=[("Steel Tank", "2", "1000.00")],
            paid=["500.00"],
        )
        ids["S4"] = _sale(
            db, no="S-2026-P-001", contact_id=asha_id, branch_id=perinthalmanna, created_by=raj["id"],
            total="300.00", source="direct", status="placed", sold_at=datetime.datetime(2026, 11, 20, 10),
            lines=[("Pipe", "3", "100.00")],
        )
        db.commit()
    return {
        "admin": admin_headers, "anu": anu_headers, "raj": raj_headers, "ids": ids,
        "chandran_phone": chandran_phone, "malappuram": malappuram, "perinthalmanna": perinthalmanna,
    }


def _ids(response) -> set[int]:
    assert response.status_code == 200, response.text
    return {row["id"] for row in response.json()["items"]}


def _row(response, sale_id):
    return next(row for row in response.json()["items"] if row["id"] == sale_id)


# ── who sees what ────────────────────────────────────────────────────────────

def test_staff_sees_only_own_branch_and_own_sales(client, world):
    ids = world["ids"]
    response = client.get(URL, headers=world["anu"])
    assert _ids(response) == {ids["S1"], ids["S2"]}
    assert response.json()["total"] == 2


def test_staff_branch_filter_is_ignored_and_cannot_widen_scope(client, world):
    ids = world["ids"]
    response = client.get(URL, params={"branch_id": world["perinthalmanna"]}, headers=world["anu"])
    assert _ids(response) == {ids["S1"], ids["S2"]}


def test_admin_sees_every_branch_and_branch_filter_applies(client, world):
    ids = world["ids"]
    assert _ids(client.get(URL, headers=world["admin"])) == set(ids.values())
    assert _ids(client.get(URL, params={"branch_id": world["perinthalmanna"]}, headers=world["admin"])) == {ids["S4"]}


def test_requires_sign_in(client):
    assert client.get(URL).status_code in (401, 403)


# ── filters and search ───────────────────────────────────────────────────────

def test_status_source_and_payment_filters(client, world):
    ids, admin = world["ids"], world["admin"]
    assert _ids(client.get(URL, params={"order_status": "placed"}, headers=admin)) == {ids["S2"], ids["S4"]}
    assert _ids(client.get(URL, params={"source": "pipeline"}, headers=admin)) == {ids["S2"]}
    assert _ids(client.get(URL, params={"payment_status": "partial"}, headers=admin)) == {ids["S3"]}
    assert _ids(client.get(URL, params={"payment_status": "unpaid"}, headers=admin)) == {ids["S2"], ids["S4"]}
    assert _ids(client.get(URL, params={"payment_status": "paid"}, headers=admin)) == {ids["S1"]}


def test_search_matches_sale_number_customer_name_and_phone(client, world):
    ids, admin = world["ids"], world["admin"]
    assert _ids(client.get(URL, params={"q": "Binu"}, headers=admin)) == {ids["S2"]}
    assert _ids(client.get(URL, params={"q": "P-001"}, headers=admin)) == {ids["S4"]}
    assert _ids(client.get(URL, params={"q": world["chandran_phone"][-6:]}, headers=admin)) == {ids["S3"]}
    assert _ids(client.get(URL, params={"q": "no-such-customer"}, headers=admin)) == set()


def test_date_range_is_inclusive_and_rejects_reversed_range(client, world):
    ids, admin = world["ids"], world["admin"]
    response = client.get(URL, params={"from": "2026-11-05", "to": "2026-11-10"}, headers=admin)
    assert _ids(response) == {ids["S2"], ids["S3"]}
    assert client.get(URL, params={"from": "2026-11-10", "to": "2026-11-05"}, headers=admin).status_code == 422


# ── money, summaries and sorting ─────────────────────────────────────────────

def test_money_fields_come_from_payments_and_are_strings(client, world):
    response = client.get(URL, headers=world["admin"])
    row = _row(response, world["ids"]["S3"])
    assert row["total_amount"] == "2000.00"
    assert row["paid_amount"] == "500.00"
    assert row["balance_due"] == "1500.00"
    assert row["payment_status"] == "partial"
    assert row["customer"]["name"] == "Chandran K"
    assert row["branch"]["name"] == "Malappuram"
    assert row["created_by"]["name"] == "Raj Sales"


def test_items_summary_names_the_first_two_lines_and_counts_the_rest(client, world):
    row = _row(client.get(URL, headers=world["admin"]), world["ids"]["S1"])
    assert row["items_summary"] == "Steel Tank ×1, Stand ×2 +1 more"
    assert row["item_count"] == 3


def test_sort_by_total_ascending_and_paging(client, world):
    ids, admin = world["ids"], world["admin"]
    params = {"sort_by": "total_amount", "sort_dir": "asc", "limit": 2}
    first = client.get(URL, params={**params, "page": 1}, headers=admin)
    second = client.get(URL, params={**params, "page": 2}, headers=admin)
    assert [row["id"] for row in first.json()["items"]] == [ids["S4"], ids["S2"]]
    assert [row["id"] for row in second.json()["items"]] == [ids["S1"], ids["S3"]]
    assert first.json()["total"] == 4
    assert first.json()["page"] == 1 and second.json()["page"] == 2


def test_default_order_is_newest_sale_first(client, world):
    ids = world["ids"]
    response = client.get(URL, headers=world["admin"])
    assert [row["id"] for row in response.json()["items"]] == [ids["S4"], ids["S3"], ids["S2"], ids["S1"]]


def test_paging_parameters_are_validated(client, world):
    assert client.get(URL, params={"limit": 0}, headers=world["admin"]).status_code == 422
    assert client.get(URL, params={"limit": 101}, headers=world["admin"]).status_code == 422
    assert client.get(URL, params={"page": 0}, headers=world["admin"]).status_code == 422
