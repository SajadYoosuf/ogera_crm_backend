"""
New sale (POST /api/v1/sales), customer lookup and customer restore.

Runs the real app on SQLite (tests/conftest.py). Contacts are created through the API; products and
leads are inserted directly, because their create routes are not needed for these rules.
"""

import itertools
from decimal import Decimal

import pytest
from sqlalchemy import select

from database import SessionLocal
from models import Employee
from models.branch import Branch
from models.lead import Lead
from models.product import Product
from models.record_log import RecordLog
from models.sale import Sale
from models.sale_item import SaleItem
from models.sale_payment import SalePayment

_PHONES = (f"96{n:08d}" for n in itertools.count(20_000_000))
SALES = "/api/v1/sales"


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


def _sale_body(phone, branch_id, **overrides):
    body = {
        "phone": phone,
        "name": None,
        "branch_id": branch_id,
        "source": "direct",
        "items": [{"name": "Steel Tank", "quantity": 2, "unit_price": "1000.00", "discount": "50.00"}],
        "payments": [{"amount": "500.00", "method": "cash"}],
        "notes": "",
        "idempotency_key": f"key-{next(_PHONES)}",
    }
    body.update(overrides)
    return body


def _product(name, price, *, active=True, offer=None):
    with SessionLocal() as db:
        product = Product(name=name, price=Decimal(price), offer_price=Decimal(offer) if offer else None, is_active=active)
        db.add(product)
        db.commit()
        return product.id


def _lead(*, phone, branch_id, assigned_to, status="new", name="Lead Person"):
    with SessionLocal() as db:
        lead = Lead(
            first_name=name, phone=phone, phone_key=phone[-10:], status=status,
            branch_id=branch_id, assigned_to=assigned_to,
        )
        db.add(lead)
        db.commit()
        return lead.id


@pytest.fixture(autouse=True)
def _no_leftover_overrides(app):
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


@pytest.fixture()
def shop(client, login, lead_source_id):
    """Admin, a Malappuram staff member (anu), a second-branch staff member (raj), and a live customer."""
    admin_headers, admin = login("admin")
    anu_headers, anu = login("anu")
    raj_headers, raj = login("raj")
    asha_id, asha_phone = _contact(client, admin_headers, lead_source_id, admin["id"], "Asha Nair")
    with SessionLocal() as db:
        branches = {b.code: b.id for b in db.scalars(select(Branch))}
        db.get(Employee, anu["id"]).branch_id = branches["malappuram"]
        db.get(Employee, raj["id"]).branch_id = branches["perinthalmanna"]
        db.commit()
    return {
        "admin": admin_headers, "anu": anu_headers, "raj": raj_headers, "admin_id": admin["id"],
        "anu_id": anu["id"], "raj_id": raj["id"],
        "asha_id": asha_id, "asha_phone": asha_phone,
        "malappuram": branches["malappuram"], "perinthalmanna": branches["perinthalmanna"],
        "client": client,
    }


# ── lookup ───────────────────────────────────────────────────────────────────

def test_lookup_none_for_unknown_number(shop):
    r = shop["client"].get(f"{SALES}/customer-lookup", params={"phone": "9000000001"}, headers=shop["anu"])
    assert r.status_code == 200 and r.json() == {"status": "none", "contact": None, "lead": None}


def test_lookup_matches_on_last_ten_digits_and_shows_card(shop):
    r = shop["client"].get(
        f"{SALES}/customer-lookup", params={"phone": "+91 " + shop["asha_phone"][:5] + " " + shop["asha_phone"][5:]},
        headers=shop["anu"],
    )
    body = r.json()
    assert r.status_code == 200
    assert body["status"] == "contact"
    assert body["contact"]["id"] == shop["asha_id"]
    assert body["contact"]["open_balance"] == "0.00"
    assert body["contact"]["last_purchase_at"] is None


def test_lookup_rejects_a_junk_phone(shop):
    r = shop["client"].get(f"{SALES}/customer-lookup", params={"phone": "abc-def"}, headers=shop["anu"])
    assert r.status_code == 422


def test_lookup_finds_an_open_lead(shop):
    phone = "9611111111"
    _lead(phone=phone, branch_id=shop["malappuram"], assigned_to=shop["anu_id"])
    r = shop["client"].get(f"{SALES}/customer-lookup", params={"phone": phone}, headers=shop["anu"])
    assert r.json()["status"] == "lead"
    assert r.json()["lead"]["name"] == "Lead Person"


# ── create ───────────────────────────────────────────────────────────────────

def test_create_for_existing_contact_computes_totals_and_balance(shop):
    r = shop["client"].post(
        SALES, json=_sale_body(shop["asha_phone"], shop["malappuram"]), headers=shop["anu"]
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["customer_match"] == "contact"
    assert body["contact_id"] == shop["asha_id"]
    assert body["total_amount"] == "1950.00"          # 2 x 1000 - 50
    assert body["paid_amount"] == "500.00"
    assert body["balance_due"] == "1450.00"
    assert body["payment_status"] == "partial"
    assert body["sale_no"].startswith(f"{body['sold_at'][:4]}-B{shop['malappuram']:03d}-")
    assert body["replayed"] is False
    with SessionLocal() as db:
        sale = db.get(Sale, body["id"])
        assert sale.created_by == shop["anu_id"]
        assert [i.product_name for i in sale.items] == ["Steel Tank"]
        assert db.scalars(select(RecordLog).where(RecordLog.entity_type == "sale", RecordLog.entity_id == sale.id)).first()


def test_sale_numbers_count_up_per_branch(shop):
    first = shop["client"].post(SALES, json=_sale_body(shop["asha_phone"], shop["malappuram"]), headers=shop["anu"]).json()
    second = shop["client"].post(SALES, json=_sale_body(shop["asha_phone"], shop["malappuram"]), headers=shop["anu"]).json()
    assert first["sale_no"].endswith("-00001") and second["sale_no"].endswith("-00002")


def test_new_customer_is_created_in_the_sale_branch_and_owned_by_the_seller(shop):
    phone = "9622222222"
    r = shop["client"].post(
        SALES, json=_sale_body(phone, shop["malappuram"], name="New Buyer"), headers=shop["anu"]
    )
    assert r.status_code == 201, r.text
    assert r.json()["customer_match"] == "new"
    with SessionLocal() as db:
        from models.contact import Contact

        contact = db.get(Contact, r.json()["contact_id"])
        assert contact.name == "New Buyer"
        assert contact.phone_key == "9622222222"
        assert contact.branch_id == shop["malappuram"]
        assert contact.assigned_to == shop["anu_id"]


def test_new_customer_without_a_name_is_refused(shop):
    r = shop["client"].post(
        SALES, json=_sale_body("9633333333", shop["malappuram"]), headers=shop["anu"]
    )
    assert r.status_code == 422
    assert "name" in r.json()["detail"].lower()


def test_open_lead_is_converted_and_attached_in_one_transaction(shop):
    phone = "9644444444"
    lead_id = _lead(phone=phone, branch_id=shop["malappuram"], assigned_to=shop["anu_id"])
    r = shop["client"].post(SALES, json=_sale_body(phone, shop["malappuram"]), headers=shop["anu"])
    assert r.status_code == 201, r.text
    assert r.json()["customer_match"] == "lead"
    with SessionLocal() as db:
        assert db.get(Lead, lead_id).status == "converted"
        assert db.get(Sale, r.json()["id"]).lead_id == lead_id


def test_staff_cannot_sell_in_another_branch(shop):
    r = shop["client"].post(
        SALES, json=_sale_body(shop["asha_phone"], shop["perinthalmanna"]), headers=shop["anu"]
    )
    assert r.status_code == 403


def test_staff_cannot_backdate_but_manager_can(shop):
    backdated = "2026-11-01T10:00:00+05:30"
    refused = shop["client"].post(
        SALES, json=_sale_body(shop["asha_phone"], shop["malappuram"], sold_at=backdated), headers=shop["anu"]
    )
    assert refused.status_code == 403
    allowed = shop["client"].post(
        SALES, json=_sale_body(shop["asha_phone"], shop["malappuram"], sold_at=backdated), headers=shop["admin"]
    )
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["sold_at"].startswith("2026-11-01")


def test_same_idempotency_key_returns_the_first_sale(shop):
    body = _sale_body(shop["asha_phone"], shop["malappuram"])
    first = shop["client"].post(SALES, json=body, headers=shop["anu"]).json()
    again = shop["client"].post(SALES, json=body, headers=shop["anu"])
    assert again.status_code == 201
    assert again.json()["id"] == first["id"]
    assert again.json()["replayed"] is True
    with SessionLocal() as db:
        assert db.query(Sale).filter(Sale.idempotency_key == body["idempotency_key"]).count() == 1


def test_inactive_product_is_refused(shop):
    product_id = _product("Old Tank", "900.00", active=False)
    body = _sale_body(shop["asha_phone"], shop["malappuram"], items=[
        {"product_id": product_id, "quantity": 1, "unit_price": "900.00", "discount": "0"},
    ])
    r = shop["client"].post(SALES, json=body, headers=shop["anu"])
    assert r.status_code == 422 and "active" in r.json()["detail"]


def test_catalogue_line_takes_the_product_name_and_price_change_needs_a_reason(shop):
    product_id = _product("Pipe", "100.00", offer="90.00")
    no_reason = _sale_body(shop["asha_phone"], shop["malappuram"], items=[
        {"product_id": product_id, "quantity": 1, "unit_price": "80.00", "discount": "0"},
    ], payments=[])
    assert shop["client"].post(SALES, json=no_reason, headers=shop["anu"]).status_code == 422

    with_reason = dict(no_reason, idempotency_key="key-pipe-2", items=[
        {"product_id": product_id, "quantity": 1, "unit_price": "80.00", "discount": "0",
         "price_override_reason": "bulk buyer"},
    ])
    r = shop["client"].post(SALES, json=with_reason, headers=shop["anu"])
    assert r.status_code == 201, r.text
    with SessionLocal() as db:
        sale = db.get(Sale, r.json()["id"])
        assert [i.product_name for i in sale.items] == ["Pipe"]
        assert "bulk buyer" in (sale.notes or "")


def test_discount_larger_than_the_line_is_refused(shop):
    body = _sale_body(shop["asha_phone"], shop["malappuram"], items=[
        {"name": "Cover", "quantity": 1, "unit_price": "100.00", "discount": "100.01"},
    ])
    assert shop["client"].post(SALES, json=body, headers=shop["anu"]).status_code == 422


def test_payments_above_the_total_are_refused(shop):
    body = _sale_body(shop["asha_phone"], shop["malappuram"], payments=[
        {"amount": "1500.00", "method": "cash"}, {"amount": "451.00", "method": "upi"},
    ])
    assert shop["client"].post(SALES, json=body, headers=shop["anu"]).status_code == 422


def test_other_payment_needs_a_note(shop):
    body = _sale_body(shop["asha_phone"], shop["malappuram"], payments=[{"amount": "10.00", "method": "other"}])
    assert shop["client"].post(SALES, json=body, headers=shop["anu"]).status_code == 422


def test_zero_payment_is_refused_and_zero_payments_are_allowed(shop):
    zero = _sale_body(shop["asha_phone"], shop["malappuram"], payments=[{"amount": "0", "method": "cash"}])
    assert shop["client"].post(SALES, json=zero, headers=shop["anu"]).status_code == 422
    none_paid = _sale_body(shop["asha_phone"], shop["malappuram"], payments=[])
    r = shop["client"].post(SALES, json=none_paid, headers=shop["anu"])
    assert r.status_code == 201 and r.json()["payment_status"] == "unpaid"


def test_refused_sale_writes_nothing(shop):
    # A new customer with no name is refused before any row is written.
    with SessionLocal() as db:
        before = db.query(Sale).count()
    shop["client"].post(SALES, json=_sale_body("9655555555", shop["malappuram"]), headers=shop["anu"])
    with SessionLocal() as db:
        assert db.query(Sale).count() == before


# ── deleted customers ────────────────────────────────────────────────────────

def test_deleted_customer_blocks_staff_and_restore_unblocks(shop):
    client = shop["client"]
    assert client.delete(f"/api/v1/contacts/{shop['asha_id']}", headers=shop["admin"]).status_code == 204

    lookup = client.get(f"{SALES}/customer-lookup", params={"phone": shop["asha_phone"]}, headers=shop["anu"]).json()
    assert lookup["status"] == "deleted_contact"

    blocked = client.post(SALES, json=_sale_body(shop["asha_phone"], shop["malappuram"]), headers=shop["anu"])
    assert blocked.status_code == 409 and "manager must restore" in blocked.json()["detail"]

    staff_restore = client.post(f"{SALES}/customers/{shop['asha_id']}/restore", headers=shop["anu"])
    assert staff_restore.status_code == 403

    restored = client.post(f"{SALES}/customers/{shop['asha_id']}/restore", headers=shop["admin"])
    assert restored.status_code == 200, restored.text
    assert client.post(SALES, json=_sale_body(shop["asha_phone"], shop["malappuram"]), headers=shop["anu"]).status_code == 201


def test_restore_refuses_when_another_live_customer_has_the_number(shop, lead_source_id):
    client = shop["client"]
    assert client.delete(f"/api/v1/contacts/{shop['asha_id']}", headers=shop["admin"]).status_code == 204
    # The number is free again, so a new live contact can take it (the contacts API allows this).
    replacement = client.post("/api/v1/contacts", json={
        "contact_type": "consumer", "name": "Replacement", "phone": shop["asha_phone"], "district": "Calicut",
        "address": "House 2", "lead_source_id": lead_source_id("meta"),
        "consumer_profile": {"house_stage": "ready"}, "assigned_to": shop["admin_id"],
    }, headers=shop["admin"])
    assert replacement.status_code == 201, replacement.text
    r = client.post(f"{SALES}/customers/{shop['asha_id']}/restore", headers=shop["admin"])
    assert r.status_code == 409
