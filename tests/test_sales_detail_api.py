"""Sale detail and changes (GET /sales/{id}, POST payments, PATCH status, PATCH items).

Runs the real app on SQLite (tests/conftest.py). Sales are created through POST /sales, using the
same fixtures as test_sales_create_api.py.
"""

from sqlalchemy import select

from database import SessionLocal
from models.record_log import RecordLog
from test_sales_create_api import SALES, _sale_body, shop  # noqa: F401  (shop is a fixture)


def _create_sale(shop, *, payments=None, headers=None, branch=None):
    body = _sale_body(shop["asha_phone"], branch or shop["malappuram"])
    if payments is not None:
        body["payments"] = payments
    r = shop["client"].post(SALES, json=body, headers=headers or shop["anu"])
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _detail(shop, sale_id, headers=None):
    return shop["client"].get(f"{SALES}/{sale_id}", headers=headers or shop["anu"])


def test_detail_shows_totals_payments_and_history(shop):
    sale_id = _create_sale(shop)
    r = _detail(shop, sale_id)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total_amount"] == "1950.00"
    assert body["paid_amount"] == "500.00"
    assert body["balance_due"] == "1450.00"
    assert body["payment_status"] == "partial"
    assert body["customer"]["id"] == shop["asha_id"]
    assert [i["product_name"] for i in body["items"]] == ["Steel Tank"]
    assert body["items"][0]["line_total"] == "1950.00"
    assert body["payments"][0]["amount"] == "500.00"
    assert any(h["action"] == "created" and h["entity_type"] == "sale" for h in body["history"])
    assert body["actions"] == {
        "can_record_payment": True, "can_cancel": False, "can_edit_items": True, "next_statuses": ["confirmed"],
    }


def test_staff_outside_scope_gets_404_and_admin_sees_any_branch(shop):
    sale_id = _create_sale(shop)
    assert _detail(shop, sale_id, shop["raj"]).status_code == 404  # other branch
    assert _detail(shop, sale_id, shop["admin"]).status_code == 200
    assert _detail(shop, 999_999, shop["admin"]).status_code == 404


def test_payment_cannot_exceed_balance_and_is_logged(shop):
    sale_id = _create_sale(shop)
    too_much = shop["client"].post(f"{SALES}/{sale_id}/payments", json={"amount": "1450.01", "method": "cash"}, headers=shop["anu"])
    assert too_much.status_code == 422
    assert "1450.00" in too_much.json()["detail"]

    ok = shop["client"].post(
        f"{SALES}/{sale_id}/payments",
        json={"amount": "1450.00", "method": "upi", "reference": "UPI-123"},
        headers=shop["anu"],
    )
    assert ok.status_code == 201, ok.text
    body = ok.json()
    assert body["balance_due"] == "0.00"
    assert body["payment_status"] == "paid"
    assert body["actions"]["can_record_payment"] is False

    with SessionLocal() as db:
        logs = db.scalars(select(RecordLog).where(RecordLog.entity_type == "sale_payment")).all()
        assert any(log.new_value == "1450.00" for log in logs)


def test_other_payment_needs_a_note(shop):
    sale_id = _create_sale(shop)
    r = shop["client"].post(f"{SALES}/{sale_id}/payments", json={"amount": "10.00", "method": "other"}, headers=shop["anu"])
    assert r.status_code == 422


def test_status_moves_forward_one_step_and_is_logged(shop):
    sale_id = _create_sale(shop)
    skip = shop["client"].patch(f"{SALES}/{sale_id}/status", json={"order_status": "delivered"}, headers=shop["anu"])
    assert skip.status_code == 422

    ok = shop["client"].patch(f"{SALES}/{sale_id}/status", json={"order_status": "confirmed"}, headers=shop["anu"])
    assert ok.status_code == 200, ok.text
    assert ok.json()["order_status"] == "confirmed"
    assert any(h["action"] == "status_changed" and h["old_value"] == "placed" and h["new_value"] == "confirmed"
               for h in ok.json()["history"])

    done = shop["client"].patch(f"{SALES}/{sale_id}/status", json={"order_status": "delivered"}, headers=shop["anu"])
    assert done.status_code == 200
    assert done.json()["actions"]["next_statuses"] == []
    assert done.json()["actions"]["can_edit_items"] is False


def test_only_manager_or_admin_cancels_with_a_reason(shop, login):
    manager_headers, _ = login("manager")
    sale_id = _create_sale(shop, payments=[])
    url = f"{SALES}/{sale_id}/status"

    assert shop["client"].patch(url, json={"order_status": "cancelled", "cancel_reason": "x"}, headers=shop["anu"]).status_code == 403
    assert shop["client"].patch(url, json={"order_status": "cancelled"}, headers=manager_headers).status_code == 422
    assert shop["client"].patch(url, json={"order_status": "cancelled", "cancel_reason": "   "}, headers=manager_headers).status_code == 422

    cancelled = shop["client"].patch(url, json={"order_status": "cancelled", "cancel_reason": "Customer changed mind"}, headers=manager_headers)
    assert cancelled.status_code == 200, cancelled.text
    body = cancelled.json()
    assert body["order_status"] == "cancelled"
    assert body["cancel_reason"] == "Customer changed mind"
    assert body["actions"]["next_statuses"] == []
    assert body["actions"]["can_record_payment"] is False
    assert body["actions"]["can_edit_items"] is False

    refused_payment = shop["client"].post(f"{SALES}/{sale_id}/payments", json={"amount": "10.00", "method": "cash"}, headers=manager_headers)
    assert refused_payment.status_code == 422


def test_sale_with_a_payment_cannot_be_cancelled(shop, login):
    manager_headers, _ = login("manager")
    sale_id = _create_sale(shop)  # has a 500.00 payment from the create form
    r = shop["client"].patch(
        f"{SALES}/{sale_id}/status", json={"order_status": "cancelled", "cancel_reason": "Oops"}, headers=manager_headers,
    )
    assert r.status_code == 422
    assert _detail(shop, sale_id, manager_headers).json()["actions"]["can_cancel"] is False


def test_items_replace_recomputes_totals_and_cannot_drop_below_paid(shop):
    sale_id = _create_sale(shop)  # total 1950.00, paid 500.00
    url = f"{SALES}/{sale_id}/items"
    line = {"name": "Stand", "quantity": 1, "unit_price": "300.00", "discount": "0"}

    too_low = shop["client"].patch(url, json={"items": [{"name": "Stand", "quantity": 1, "unit_price": "400.00", "discount": "0"}]}, headers=shop["anu"])
    assert too_low.status_code == 422
    assert "already paid" in too_low.json()["detail"]

    ok = shop["client"].patch(url, json={"items": [line, {"name": "Cover", "quantity": 2, "unit_price": "250.00", "discount": "10.00"}]}, headers=shop["anu"])
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["total_amount"] == "790.00"  # 300 + (500 - 10)
    assert body["balance_due"] == "290.00"
    assert [i["product_name"] for i in body["items"]] == ["Stand", "Cover"]


def test_items_locked_once_delivered(shop):
    sale_id = _create_sale(shop)
    shop["client"].patch(f"{SALES}/{sale_id}/status", json={"order_status": "confirmed"}, headers=shop["anu"])
    shop["client"].patch(f"{SALES}/{sale_id}/status", json={"order_status": "delivered"}, headers=shop["anu"])
    r = shop["client"].patch(
        f"{SALES}/{sale_id}/items",
        json={"items": [{"name": "Stand", "quantity": 1, "unit_price": "1.00", "discount": "0"}]},
        headers=shop["anu"],
    )
    assert r.status_code == 422
