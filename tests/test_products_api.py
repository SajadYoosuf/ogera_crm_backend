"""
Phase 6 — products API, product field definitions, and contact product lines.

Covers the rules the phase asks for:
    - staff cannot write products or product field definitions; admin and manager can
    - attaching a product that is already attached updates the existing row
    - the unit price snapshot is stored at attach time and not rewritten by later price changes
    - contact product endpoints follow the contact access rules (lead_access.py)
"""

import itertools
from decimal import Decimal

import pytest

from database import SessionLocal
from models.record_log import RecordLog

_PHONES = (f"98{n:08d}" for n in itertools.count(20_000_000))


@pytest.fixture(autouse=True)
def _no_leftover_overrides(app):
    """tests/test_contacts_module.py sets app.dependency_overrides and never clears them.
    Left in place, they replace the signed-in user and the database for this module, so each test
    here starts with no overrides."""
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


def _contact(client, headers, lead_source_id, owner_id):
    body = {
        "contact_type": "consumer", "name": "Product Buyer", "phone": next(_PHONES), "district": "Calicut",
        "address": "House 1", "lead_source_id": lead_source_id("meta"),
        "consumer_profile": {"house_stage": "ready"}, "assigned_to": owner_id,
    }
    response = client.post("/api/v1/contacts", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _product(client, headers, **overrides):
    body = {"name": "Steel Tank 1000L", "price": "15000.00", "sku": "TANK-1000", "data": {}}
    body.update(overrides)
    response = client.post("/api/v1/products", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


# ── 6.1 products: who may write ───────────────────────────────────────────────

def test_staff_cannot_create_or_change_products(client, login):
    admin_headers, _ = login("admin")
    anu_headers, _ = login("anu")
    product = _product(client, admin_headers)

    assert client.post("/api/v1/products", json={"name": "X", "price": "10"}, headers=anu_headers).status_code == 403
    assert client.patch(f"/api/v1/products/{product['id']}", json={"price": "1"}, headers=anu_headers).status_code == 403


def test_staff_can_read_the_catalogue(client, login):
    admin_headers, _ = login("admin")
    anu_headers, _ = login("anu")
    product = _product(client, admin_headers)

    assert client.get("/api/v1/products", headers=anu_headers).status_code == 200
    assert client.get(f"/api/v1/products/{product['id']}", headers=anu_headers).status_code == 200


def test_manager_can_create_and_change_products(client, login):
    manager_headers, _ = login("manager")
    product = _product(client, manager_headers)

    response = client.patch(f"/api/v1/products/{product['id']}", json={"price": "14500.00"}, headers=manager_headers)
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["price"]) == Decimal("14500.00")


def test_deactivate_is_a_patch_not_a_delete(client, login):
    admin_headers, _ = login("admin")
    product = _product(client, admin_headers)

    response = client.patch(f"/api/v1/products/{product['id']}", json={"is_active": False}, headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["is_active"] is False
    assert client.get(f"/api/v1/products/{product['id']}", headers=admin_headers).status_code == 200


def test_list_filters_by_name_or_sku_and_active_flag(client, login):
    admin_headers, _ = login("admin")
    _product(client, admin_headers, name="Steel Tank 1000L", sku="TANK-1000")
    retired = _product(client, admin_headers, name="Pipe Joint", sku="JOINT-9")
    client.patch(f"/api/v1/products/{retired['id']}", json={"is_active": False}, headers=admin_headers)

    by_name = client.get("/api/v1/products", params={"q": "tank"}, headers=admin_headers).json()
    assert [p["sku"] for p in by_name["items"]] == ["TANK-1000"]

    by_sku = client.get("/api/v1/products", params={"q": "joint-9"}, headers=admin_headers).json()
    assert [p["name"] for p in by_sku["items"]] == ["Pipe Joint"]

    active_only = client.get("/api/v1/products", params={"active": "true"}, headers=admin_headers).json()
    assert all(p["is_active"] for p in active_only["items"])
    assert active_only["total"] == 1


def test_list_pages_and_reports_total(client, login):
    admin_headers, _ = login("admin")
    for n in range(3):
        _product(client, admin_headers, name=f"Item {n}", sku=f"SKU-{n}")

    page = client.get("/api/v1/products", params={"limit": 2, "skip": 0}, headers=admin_headers).json()
    assert page["total"] == 3
    assert len(page["items"]) == 2


def test_list_rows_carry_show_in_list_fields_only(client, login):
    admin_headers, _ = login("admin")
    client.post("/api/v1/product-field-definitions", headers=admin_headers, json={
        "field_name": "capacity_litres", "field_label": "Capacity", "field_type": "number", "show_in_list": True,
    })
    client.post("/api/v1/product-field-definitions", headers=admin_headers, json={
        "field_name": "warranty_years", "field_label": "Warranty", "field_type": "number", "show_in_list": False,
    })
    _product(client, admin_headers, data={"capacity_litres": 1000, "warranty_years": 5})

    row = client.get("/api/v1/products", headers=admin_headers).json()["items"][0]
    assert [f["field_name"] for f in row["list_fields"]] == ["capacity_litres"]
    assert row["list_fields"][0]["value"] == 1000


def test_offer_above_price_is_refused(client, login):
    admin_headers, _ = login("admin")
    response = client.post("/api/v1/products", headers=admin_headers, json={
        "name": "Bad", "price": "100.00", "offer_price": "120.00",
    })
    assert response.status_code == 422


def test_patch_can_clear_offer_price_with_null(client, login):
    admin_headers, _ = login("admin")
    product = _product(client, admin_headers, price="1000.00", offer_price="900.00")

    response = client.patch(f"/api/v1/products/{product['id']}", json={"offer_price": None}, headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["offer_price"] is None


def test_patch_refuses_null_price(client, login):
    admin_headers, _ = login("admin")
    product = _product(client, admin_headers)

    response = client.patch(f"/api/v1/products/{product['id']}", json={"price": None}, headers=admin_headers)
    assert response.status_code == 422


# ── 6.2 / 6.3 product field definitions and contact field write roles ─────────

def test_staff_cannot_write_product_field_definitions(client, login):
    admin_headers, _ = login("admin")
    anu_headers, _ = login("anu")
    created = client.post("/api/v1/product-field-definitions", headers=admin_headers, json={
        "field_name": "material", "field_label": "Material", "field_type": "dropdown", "options": ["steel", "plastic"],
    })
    assert created.status_code == 201, created.text
    defn_id = created.json()["id"]

    assert client.post("/api/v1/product-field-definitions", headers=anu_headers, json={
        "field_name": "colour", "field_label": "Colour", "field_type": "text",
    }).status_code == 403
    assert client.patch(f"/api/v1/product-field-definitions/by-id/{defn_id}", headers=anu_headers,
                        json={"is_active": False}).status_code == 403


def test_staff_can_read_active_product_definitions_but_not_all(client, login):
    admin_headers, _ = login("admin")
    anu_headers, _ = login("anu")
    client.post("/api/v1/product-field-definitions", headers=admin_headers, json={
        "field_name": "material", "field_label": "Material", "field_type": "text",
    })

    assert client.get("/api/v1/product-field-definitions", headers=anu_headers).status_code == 200
    assert client.get("/api/v1/product-field-definitions/all", headers=anu_headers).status_code == 403
    assert client.get("/api/v1/product-field-definitions/all", headers=admin_headers).status_code == 200


def test_manager_can_write_product_field_definitions(client, login):
    manager_headers, _ = login("manager")
    response = client.post("/api/v1/product-field-definitions", headers=manager_headers, json={
        "field_name": "capacity_litres", "field_label": "Capacity", "field_type": "number",
    })
    assert response.status_code == 201, response.text


def test_product_field_definition_rejects_options_on_a_number_field(client, login):
    admin_headers, _ = login("admin")
    response = client.post("/api/v1/product-field-definitions", headers=admin_headers, json={
        "field_name": "capacity_litres", "field_label": "Capacity", "field_type": "number", "options": ["a"],
    })
    assert response.status_code == 422


def test_staff_cannot_write_contact_field_definitions_but_manager_can(client, login):
    admin_headers, _ = login("admin")
    manager_headers, _ = login("manager")
    anu_headers, _ = login("anu")
    body = {"entity_type": "consumer", "field_name": "roof_type", "field_label": "Roof", "field_type": "text"}

    assert client.post("/api/v1/contact-field-definitions", headers=anu_headers, json=body).status_code == 403
    assert client.post("/api/v1/contact-field-definitions", headers=manager_headers, json=body).status_code == 201

    other = {**body, "field_name": "roof_colour", "field_label": "Roof colour"}
    assert client.post("/api/v1/contact-field-definitions", headers=admin_headers, json=other).status_code == 201


# ── 6.4 / 6.5 contact product lines ───────────────────────────────────────────

def test_attach_stores_the_current_effective_price_as_snapshot(client, login, lead_source_id):
    admin_headers, _ = login("admin")
    anu_headers, anu = login("anu")
    contact = _contact(client, anu_headers, lead_source_id, anu["id"])
    plain = _product(client, admin_headers, name="Plain", sku="P-1", price="15000.00")
    discounted = _product(client, admin_headers, name="Sale", sku="S-1", price="15000.00", offer_price="13500.00")

    plain_line = client.post(f"/api/v1/contacts/{contact['id']}/products", headers=anu_headers,
                             json={"product_id": plain["id"], "quantity": "1"})
    sale_line = client.post(f"/api/v1/contacts/{contact['id']}/products", headers=anu_headers,
                            json={"product_id": discounted["id"], "quantity": "2"})

    assert plain_line.status_code == 201, plain_line.text
    assert Decimal(plain_line.json()["unit_price_snapshot"]) == Decimal("15000.00")
    assert Decimal(sale_line.json()["unit_price_snapshot"]) == Decimal("13500.00")


def test_snapshot_is_not_rewritten_by_a_later_price_change(client, login, lead_source_id):
    admin_headers, _ = login("admin")
    anu_headers, anu = login("anu")
    contact = _contact(client, anu_headers, lead_source_id, anu["id"])
    product = _product(client, admin_headers, price="15000.00")

    client.post(f"/api/v1/contacts/{contact['id']}/products", headers=anu_headers,
                json={"product_id": product["id"], "quantity": "1"})
    client.patch(f"/api/v1/products/{product['id']}", json={"price": "16000.00"}, headers=admin_headers)

    lines = client.get(f"/api/v1/contacts/{contact['id']}/products", headers=anu_headers).json()
    assert Decimal(lines[0]["unit_price_snapshot"]) == Decimal("15000.00")


def test_attaching_an_existing_product_updates_the_row(client, login, lead_source_id):
    admin_headers, _ = login("admin")
    anu_headers, anu = login("anu")
    contact = _contact(client, anu_headers, lead_source_id, anu["id"])
    product = _product(client, admin_headers, price="15000.00")
    url = f"/api/v1/contacts/{contact['id']}/products"

    first = client.post(url, headers=anu_headers, json={"product_id": product["id"], "quantity": "1", "notes": "first"})
    second = client.post(url, headers=anu_headers, json={"product_id": product["id"], "quantity": "3", "notes": "second"})

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert Decimal(second.json()["quantity"]) == Decimal("3")
    assert second.json()["notes"] == "second"

    lines = client.get(url, headers=anu_headers).json()
    assert len(lines) == 1


def test_patch_changes_quantity_and_notes_and_keeps_the_snapshot(client, login, lead_source_id):
    admin_headers, _ = login("admin")
    anu_headers, anu = login("anu")
    contact = _contact(client, anu_headers, lead_source_id, anu["id"])
    product = _product(client, admin_headers, price="15000.00")
    url = f"/api/v1/contacts/{contact['id']}/products/{product['id']}"
    client.post(f"/api/v1/contacts/{contact['id']}/products", headers=anu_headers,
                json={"product_id": product["id"], "quantity": "1"})

    response = client.patch(url, headers=anu_headers, json={"quantity": "5", "notes": "bulk"})

    assert response.status_code == 200, response.text
    assert Decimal(response.json()["quantity"]) == Decimal("5")
    assert Decimal(response.json()["unit_price_snapshot"]) == Decimal("15000.00")


def test_detach_removes_the_line_and_writes_a_record_log(client, login, lead_source_id):
    admin_headers, _ = login("admin")
    anu_headers, anu = login("anu")
    contact = _contact(client, anu_headers, lead_source_id, anu["id"])
    product = _product(client, admin_headers, name="Steel Tank 1000L")
    url = f"/api/v1/contacts/{contact['id']}/products/{product['id']}"
    client.post(f"/api/v1/contacts/{contact['id']}/products", headers=anu_headers,
                json={"product_id": product["id"], "quantity": "1"})

    response = client.delete(url, headers=anu_headers)

    assert response.status_code == 204
    assert client.get(f"/api/v1/contacts/{contact['id']}/products", headers=anu_headers).json() == []
    with SessionLocal() as db:
        logs = db.query(RecordLog).filter(
            RecordLog.entity_type == "contact",
            RecordLog.entity_id == contact["id"],
            RecordLog.action == "product_detached",
        ).all()
        assert len(logs) == 1
        assert "Steel Tank 1000L" in logs[0].old_value


def test_employee_cannot_attach_to_someone_elses_contact(client, login, lead_source_id):
    admin_headers, _ = login("admin")
    raj_headers, raj = login("raj")
    anu_headers, _ = login("anu")
    contact = _contact(client, raj_headers, lead_source_id, raj["id"])
    product = _product(client, admin_headers)

    response = client.post(f"/api/v1/contacts/{contact['id']}/products", headers=anu_headers,
                           json={"product_id": product["id"], "quantity": "1"})

    assert response.status_code == 403


def test_any_employee_can_read_a_contact_product_list(client, login, lead_source_id):
    admin_headers, _ = login("admin")
    raj_headers, raj = login("raj")
    anu_headers, _ = login("anu")
    contact = _contact(client, raj_headers, lead_source_id, raj["id"])
    product = _product(client, admin_headers)
    client.post(f"/api/v1/contacts/{contact['id']}/products", headers=raj_headers,
                json={"product_id": product["id"], "quantity": "1"})

    response = client.get(f"/api/v1/contacts/{contact['id']}/products", headers=anu_headers)
    assert response.status_code == 200
    assert response.json()[0]["product_name"] == product["name"]


def test_inactive_product_cannot_be_newly_attached(client, login, lead_source_id):
    admin_headers, _ = login("admin")
    anu_headers, anu = login("anu")
    contact = _contact(client, anu_headers, lead_source_id, anu["id"])
    product = _product(client, admin_headers, is_active=False)

    response = client.post(f"/api/v1/contacts/{contact['id']}/products", headers=anu_headers,
                           json={"product_id": product["id"], "quantity": "1"})
    assert response.status_code == 422


def test_zero_quantity_is_refused(client, login, lead_source_id):
    admin_headers, _ = login("admin")
    anu_headers, anu = login("anu")
    contact = _contact(client, anu_headers, lead_source_id, anu["id"])
    product = _product(client, admin_headers)

    response = client.post(f"/api/v1/contacts/{contact['id']}/products", headers=anu_headers,
                           json={"product_id": product["id"], "quantity": "0"})
    assert response.status_code == 422
