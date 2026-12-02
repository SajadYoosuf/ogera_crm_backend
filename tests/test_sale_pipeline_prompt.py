"""
Sale prompt from the pipeline: stage move to Won (BE-23), sale prefill (BE-24),
pipeline-sourced sale rule (BE-25) and the computed "Sale pending" flag (DB-14).

Runs the real app on SQLite (tests/conftest.py). Contacts are created through the API.
"""

import itertools
from decimal import Decimal

from sqlalchemy import select

from database import SessionLocal
from models.pipeline_stage import PipelineStage
from models.product import Product
from models.sale import Sale

_PHONES = (f"95{n:08d}" for n in itertools.count(30_000_000))
SALES = "/api/v1/sales"


def _stage_id(slug, contact_type="consumer"):
    with SessionLocal() as db:
        return db.scalar(
            select(PipelineStage.id).where(
                PipelineStage.slug == slug,
                PipelineStage.contact_type == contact_type,
                PipelineStage.is_active == 1,
            )
        )


def _product(name, price, offer=None):
    with SessionLocal() as db:
        product = Product(name=name, price=Decimal(price), offer_price=Decimal(offer) if offer else None, is_active=True)
        db.add(product)
        db.commit()
        return product.id


def _sale_count(contact_id):
    with SessionLocal() as db:
        return len(db.scalars(select(Sale).where(Sale.contact_id == contact_id)).all())


def _sale_body(phone, branch_id, contact_id, key):
    return {
        "phone": phone, "name": None, "branch_id": branch_id, "source": "pipeline", "contact_id": contact_id,
        "items": [{"name": "Steel Tank", "quantity": 1, "unit_price": "1000.00"}],
        "payments": [], "notes": "", "idempotency_key": key,
    }


def _rows(client, headers):
    response = client.get("/api/v1/contacts", params={"contact_type": "consumer", "limit": 100}, headers=headers)
    assert response.status_code == 200, response.text
    return {row["id"]: row for row in response.json()["items"]}


def test_move_to_won_asks_for_a_sale_and_creates_nothing(client, login, lead_source_id):
    admin_headers, admin = login("admin")
    phone = next(_PHONES)
    contact_id = client.post(
        "/api/v1/contacts",
        json={"contact_type": "consumer", "name": "Won Prompt", "phone": phone, "district": "Calicut",
              "address": "House 1", "lead_source_id": lead_source_id("meta"),
              "consumer_profile": {"house_stage": "ready"}, "assigned_to": admin["id"]},
        headers=admin_headers,
    ).json()["id"]

    with SessionLocal() as db:
        early_stage = db.scalar(
            select(PipelineStage.id).where(
                PipelineStage.contact_type == "consumer",
                PipelineStage.is_active == 1,
                PipelineStage.slug != "won",
            ).order_by(PipelineStage.id)
        )
    other = client.post(f"/api/v1/contacts/{contact_id}/stage", json={"stage_id": early_stage}, headers=admin_headers)
    assert other.status_code == 201, other.text
    assert other.json()["sale_prompt"] is False

    won = client.post(f"/api/v1/contacts/{contact_id}/stage", json={"stage_id": _stage_id("won")}, headers=admin_headers)
    assert won.status_code == 201, won.text
    body = won.json()
    assert body["sale_prompt"] is True
    assert body["contact_id"] == contact_id
    assert _sale_count(contact_id) == 0


def test_pipeline_sale_needs_a_won_row(client, login, lead_source_id):
    admin_headers, admin = login("admin")
    phone = next(_PHONES)
    contact_id = client.post(
        "/api/v1/contacts",
        json={"contact_type": "consumer", "name": "No Won Yet", "phone": phone, "district": "Calicut",
              "address": "House 1", "lead_source_id": lead_source_id("meta"),
              "consumer_profile": {"house_stage": "ready"}, "assigned_to": admin["id"]},
        headers=admin_headers,
    ).json()["id"]
    with SessionLocal() as db:
        from models.branch import Branch
        branch_id = db.scalar(select(Branch.id))
    body = _sale_body(phone, branch_id, contact_id, "pipeline-no-won-1")
    refused = client.post(SALES, json=body, headers=admin_headers)
    assert refused.status_code == 422, refused.text
    assert "Won" in refused.json()["detail"]
    assert _sale_count(contact_id) == 0


def test_sale_pending_until_a_sale_follows_the_won_row(client, login, lead_source_id):
    admin_headers, admin = login("admin")
    phone = next(_PHONES)
    contact_id = client.post(
        "/api/v1/contacts",
        json={"contact_type": "consumer", "name": "Pending Person", "phone": phone, "district": "Calicut",
              "address": "House 1", "lead_source_id": lead_source_id("meta"),
              "consumer_profile": {"house_stage": "ready"}, "assigned_to": admin["id"]},
        headers=admin_headers,
    ).json()["id"]
    assert client.post(f"/api/v1/contacts/{contact_id}/stage", json={"stage_id": _stage_id("won")}, headers=admin_headers).status_code == 201

    assert _rows(client, admin_headers)[contact_id]["sale_pending"] is True

    with SessionLocal() as db:
        from models.branch import Branch
        branch_id = db.scalar(select(Branch.id))
    created = client.post(SALES, json=_sale_body(phone, branch_id, contact_id, "pipeline-pending-1"), headers=admin_headers)
    assert created.status_code == 201, created.text
    assert _rows(client, admin_headers)[contact_id]["sale_pending"] is False


def test_sale_prefill_returns_products_with_offer_prices(client, login, lead_source_id):
    admin_headers, admin = login("admin")
    phone = next(_PHONES)
    contact_id = client.post(
        "/api/v1/contacts",
        json={"contact_type": "consumer", "name": "Prefill Person", "phone": phone, "district": "Calicut",
              "address": "House 1", "lead_source_id": lead_source_id("meta"),
              "consumer_profile": {"house_stage": "ready"}, "assigned_to": admin["id"]},
        headers=admin_headers,
    ).json()["id"]
    tank = _product("Prefill Tank", "1000.00", offer="900.00")
    attached = client.post(
        f"/api/v1/contacts/{contact_id}/products",
        json={"product_id": tank, "quantity": "2", "notes": "blue, delivered"},
        headers=admin_headers,
    )
    assert attached.status_code == 201, attached.text

    response = client.get(f"/api/v1/contacts/{contact_id}/sale-prefill", headers=admin_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["contact_id"] == contact_id and body["phone"] == phone
    assert body["has_won"] is False
    (item,) = body["items"]
    assert item["product_id"] == tank
    assert Decimal(item["quantity"]) == Decimal("2")
    assert item["notes"] == "blue, delivered"
    assert Decimal(item["list_price"]) == Decimal("1000.00")
    assert Decimal(item["unit_price"]) == Decimal("900.00")


# ── US-A1-01: stage move to `quotation` returns quotation_prompt ──────────────

def test_move_to_quotation_returns_quotation_prompt(client, login, lead_source_id):
    """US-A1-01: moving a consumer to the Quotation stage signals the frontend to offer creating a quote."""
    admin_headers, admin = login("admin")
    phone = next(_PHONES)
    contact_id = client.post(
        "/api/v1/contacts",
        json={"contact_type": "consumer", "name": "Quotation Prompt", "phone": phone, "district": "Calicut",
              "address": "House 1", "lead_source_id": lead_source_id("meta"),
              "consumer_profile": {"house_stage": "ready"}, "assigned_to": admin["id"]},
        headers=admin_headers,
    ).json()["id"]

    quot_stage_id = _stage_id("quotation")
    r = client.post(f"/api/v1/contacts/{contact_id}/stage",
                    json={"stage_id": quot_stage_id}, headers=admin_headers)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["quotation_prompt"] is True, "expected quotation_prompt=True when moving to quotation stage"
    assert body["sale_prompt"] is False, "sale_prompt must stay False on quotation move"


def test_move_to_non_quotation_stage_has_no_quotation_prompt(client, login, lead_source_id):
    """Moving to a stage other than quotation must not set quotation_prompt."""
    admin_headers, admin = login("admin")
    phone = next(_PHONES)
    contact_id = client.post(
        "/api/v1/contacts",
        json={"contact_type": "consumer", "name": "No Quot Prompt", "phone": phone, "district": "Calicut",
              "address": "House 1", "lead_source_id": lead_source_id("meta"),
              "consumer_profile": {"house_stage": "ready"}, "assigned_to": admin["id"]},
        headers=admin_headers,
    ).json()["id"]

    with SessionLocal() as db:
        early_stage = db.scalar(
            select(PipelineStage.id).where(
                PipelineStage.contact_type == "consumer",
                PipelineStage.is_active == 1,
                PipelineStage.slug.notin_(["quotation", "won"]),
            ).order_by(PipelineStage.id)
        )
    r = client.post(f"/api/v1/contacts/{contact_id}/stage",
                    json={"stage_id": early_stage}, headers=admin_headers)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["quotation_prompt"] is False
    assert body["sale_prompt"] is False
