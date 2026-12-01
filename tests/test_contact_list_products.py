"""GET /contacts carries each row's product count and summed amount, so the pipeline board needs no extra calls."""
from decimal import Decimal

from tests.test_contact_list_stage import _create, _rows  # noqa: F401  (shared helpers)


def _product(client, headers, name, price, offer=None) -> int:
    body = {"name": name, "price": price}
    if offer is not None:
        body["offer_price"] = offer
    response = client.post("/api/v1/products", headers=headers, json=body)
    assert response.status_code in (200, 201), response.text
    return response.json()["id"]


def _attach(client, headers, contact_id, product_id, quantity):
    response = client.post(
        f"/api/v1/contacts/{contact_id}/products",
        headers=headers,
        json={"product_id": product_id, "quantity": quantity},
    )
    assert response.status_code in (200, 201), response.text


def test_list_row_sums_attached_products(client, login, lead_source_id):
    headers, _ = login("admin")
    contact_id = _create(client, headers, lead_source_id("website"), "consumer", "9200000001")
    tank = _product(client, headers, "Tank 500L", "1000.00", offer="900.00")
    pump = _product(client, headers, "Pump", "250.50")
    _attach(client, headers, contact_id, tank, "2")
    _attach(client, headers, contact_id, pump, "1.5")

    row = _rows(client, headers, "consumer")[contact_id]

    assert row["products_count"] == 2
    # 2 × 900.00 (offer price snapshot) + 1.5 × 250.50
    assert Decimal(row["products_total"]) == Decimal("2175.75")


def test_list_row_without_products_is_zero(client, login, lead_source_id):
    headers, _ = login("admin")
    contact_id = _create(client, headers, lead_source_id("website"), "consumer", "9200000002")

    row = _rows(client, headers, "consumer")[contact_id]

    assert row["products_count"] == 0
    assert Decimal(row["products_total"]) == Decimal("0")
