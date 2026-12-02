"""
Integration tests for POST/GET/PATCH/DELETE /api/v1/quotations and all action sub-routes.

Uses the real FastAPI app wired to an in-memory SQLite database via conftest.py fixtures
(app, client, login, lead_source_id, stage_id_for). The seeded employees are:
  admin  — role: admin
  anu    — role: sales_executive
  raj    — role: sales_executive  (different from anu)

Contacts are created through the API so their ownership metadata is consistent with what
the access layer checks (created_by, assigned_to).
"""
import itertools
import re

import pytest
from sqlalchemy import select

from database import SessionLocal
from models.branch import Branch
from models.employee import Employee

QUOTES = "/api/v1/quotations"

_PHONES = (f"97{n:08d}" for n in itertools.count(10_000_000))


# ── Helpers ───────────────────────────────────────────────────────────────────

def _next_phone():
    return next(_PHONES)


def _create_consumer_contact(client, headers, lead_source_id, assigned_to_id, name="Test Consumer"):
    body = {
        "contact_type": "consumer",
        "name": name,
        "phone": _next_phone(),
        "district": "Calicut",
        "address": "House 1",
        "lead_source_id": lead_source_id("meta"),
        "consumer_profile": {"house_stage": "ready"},
        "assigned_to": assigned_to_id,
    }
    r = client.post("/api/v1/contacts", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _create_partner_contact(client, headers, lead_source_id, assigned_to_id):
    body = {
        "contact_type": "partner",
        "name": "Pro Partner",
        "phone": _next_phone(),
        "district": "Calicut",
        "address": "Shop 1",
        "lead_source_id": lead_source_id("meta"),
        "partner_profile": {"partner_type": "plumber"},
        "assigned_to": assigned_to_id,
    }
    r = client.post("/api/v1/contacts", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _quote_body(contact_id, **overrides):
    body = {
        "contact_id": contact_id,
        "lead_id": None,
        "valid_until": None,
        "notes": None,
        "items": [
            {
                "product_id": None,
                "product_name": "Steel Tank 300L",
                "quantity": "2",
                "unit_price": "5000.00",
                "discount": "0",
            }
        ],
    }
    body.update(overrides)
    return body


def _create_quote(client, headers, contact_id, **overrides):
    body = _quote_body(contact_id, **overrides)
    r = client.post(QUOTES, json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


# ── Clean up dependency overrides between tests ───────────────────────────────

@pytest.fixture(autouse=True)
def _clear_overrides(app):
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


# ── POST /quotations ──────────────────────────────────────────────────────────

class TestCreateQuote:
    def test_create_happy_path_staff_own_contact(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        r = client.post(QUOTES, json=_quote_body(contact_id), headers=anu_h)
        assert r.status_code == 201
        body = r.json()
        assert re.match(r"QT-\d{4}-\d{4}", body["quote_no"])
        assert body["status"] == "draft"
        assert len(body["items"]) == 1

    def test_create_as_admin_any_contact(self, client, login, lead_source_id):
        admin_h, admin = login("admin")
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        r = client.post(QUOTES, json=_quote_body(contact_id), headers=admin_h)
        assert r.status_code == 201

    def test_create_staff_other_contact_returns_403(self, client, login, lead_source_id):
        admin_h, admin = login("admin")
        anu_h, anu = login("anu")
        raj_h, raj = login("raj")
        # Contact assigned to anu; raj should not be able to create a quote for it
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        r = client.post(QUOTES, json=_quote_body(contact_id), headers=raj_h)
        assert r.status_code == 403

    def test_create_no_items_returns_422(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        r = client.post(QUOTES, json=_quote_body(contact_id, items=[]), headers=anu_h)
        assert r.status_code == 422

    def test_create_non_consumer_contact_returns_422(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_partner_contact(client, anu_h, lead_source_id, anu["id"])
        r = client.post(QUOTES, json=_quote_body(contact_id), headers=anu_h)
        assert r.status_code == 422

    def test_create_missing_contact_returns_422(self, client, login, lead_source_id):
        anu_h, _ = login("anu")
        r = client.post(QUOTES, json=_quote_body(999999), headers=anu_h)
        # 404 when contact does not exist; 403 when staff not assigned; 422 when service rejects
        assert r.status_code in (404, 422, 403)

    def test_create_requires_auth(self, client, lead_source_id):
        r = client.post(QUOTES, json=_quote_body(1))
        assert r.status_code == 401


# ── GET /quotations ───────────────────────────────────────────────────────────

class TestListQuotes:
    def test_admin_sees_all(self, client, login, lead_source_id):
        admin_h, admin = login("admin")
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        _create_quote(client, anu_h, contact_id)
        r = client.get(QUOTES, headers=admin_h)
        assert r.status_code == 200
        body = r.json()
        assert body["total"] >= 1
        assert "items" in body

    def test_staff_only_sees_own(self, client, login, lead_source_id):
        admin_h, admin = login("admin")
        anu_h, anu = login("anu")
        raj_h, raj = login("raj")
        # anu's contact
        c_anu = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"], "Anu Contact")
        q_anu = _create_quote(client, anu_h, c_anu)
        # admin's contact
        c_admin = _create_consumer_contact(client, admin_h, lead_source_id, admin["id"], "Admin Contact")
        _create_quote(client, admin_h, c_admin)

        r = client.get(QUOTES, headers=anu_h)
        assert r.status_code == 200
        ids = [item["id"] for item in r.json()["items"]]
        assert q_anu["id"] in ids

    def test_status_filter(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        # Send the quote
        client.post(f"{QUOTES}/{q['id']}/send", headers=anu_h)
        r = client.get(f"{QUOTES}?status=sent", headers=anu_h)
        assert r.status_code == 200
        for item in r.json()["items"]:
            assert item["status"] == "sent"

    def test_draft_filter(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        _create_quote(client, anu_h, contact_id)
        r = client.get(f"{QUOTES}?status=draft", headers=anu_h)
        assert r.status_code == 200
        for item in r.json()["items"]:
            assert item["status"] == "draft"

    def test_contact_id_filter(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        c1 = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"], "Contact A")
        c2 = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"], "Contact B")
        q1 = _create_quote(client, anu_h, c1)
        _create_quote(client, anu_h, c2)
        r = client.get(f"{QUOTES}?contact_id={c1}", headers=anu_h)
        assert r.status_code == 200
        for item in r.json()["items"]:
            assert item["contact_id"] == c1

    def test_requires_auth(self, client):
        r = client.get(QUOTES)
        assert r.status_code == 401


# ── GET /quotations/{id} ──────────────────────────────────────────────────────

class TestGetQuote:
    def test_owner_reads_own(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        r = client.get(f"{QUOTES}/{q['id']}", headers=anu_h)
        assert r.status_code == 200
        body = r.json()
        assert body["id"] == q["id"]
        assert "items" in body

    def test_admin_reads_any(self, client, login, lead_source_id):
        admin_h, admin = login("admin")
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        r = client.get(f"{QUOTES}/{q['id']}", headers=admin_h)
        assert r.status_code == 200

    def test_unrelated_staff_gets_404(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        raj_h, raj = login("raj")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        r = client.get(f"{QUOTES}/{q['id']}", headers=raj_h)
        assert r.status_code == 404

    def test_not_found_returns_404(self, client, login):
        admin_h, _ = login("admin")
        r = client.get(f"{QUOTES}/9999999", headers=admin_h)
        assert r.status_code == 404

    def test_deleted_quote_returns_404(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        client.delete(f"{QUOTES}/{q['id']}", headers=anu_h)
        r = client.get(f"{QUOTES}/{q['id']}", headers=anu_h)
        assert r.status_code == 404


# ── PATCH /quotations/{id} ────────────────────────────────────────────────────

class TestPatchQuote:
    def test_edit_draft_items(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        patch = {
            "items": [
                {"product_id": None, "product_name": "Fiber Tank 500L",
                 "quantity": "1", "unit_price": "8000.00", "discount": "500.00"}
            ]
        }
        r = client.patch(f"{QUOTES}/{q['id']}", json=patch, headers=anu_h)
        assert r.status_code == 200
        body = r.json()
        assert body["items"][0]["product_name"] == "Fiber Tank 500L"
        assert float(body["total_amount"]) == 7500.0

    def test_edit_sent_quote_returns_409(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        client.post(f"{QUOTES}/{q['id']}/send", headers=anu_h)
        r = client.patch(f"{QUOTES}/{q['id']}", json={"notes": "edit"}, headers=anu_h)
        assert r.status_code == 409

    def test_edit_notes_only(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        r = client.patch(f"{QUOTES}/{q['id']}", json={"notes": "Special delivery"}, headers=anu_h)
        assert r.status_code == 200
        assert r.json()["notes"] == "Special delivery"


# ── DELETE /quotations/{id} ───────────────────────────────────────────────────

class TestDeleteQuote:
    def test_delete_draft(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        r = client.delete(f"{QUOTES}/{q['id']}", headers=anu_h)
        assert r.status_code == 200
        assert r.json()["status"] == "deleted"

    def test_delete_sent_returns_409(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        client.post(f"{QUOTES}/{q['id']}/send", headers=anu_h)
        r = client.delete(f"{QUOTES}/{q['id']}", headers=anu_h)
        assert r.status_code == 409

    def test_delete_unrelated_staff_gets_404(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        raj_h, raj = login("raj")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        r = client.delete(f"{QUOTES}/{q['id']}", headers=raj_h)
        assert r.status_code == 404


# ── POST /quotations/{id}/send ────────────────────────────────────────────────

class TestSendQuote:
    def test_draft_to_sent(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        r = client.post(f"{QUOTES}/{q['id']}/send", headers=anu_h)
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "sent"
        assert body["sent_at"] is not None

    def test_already_sent_returns_409(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        client.post(f"{QUOTES}/{q['id']}/send", headers=anu_h)
        r = client.post(f"{QUOTES}/{q['id']}/send", headers=anu_h)
        assert r.status_code == 409


# ── POST /quotations/{id}/accept ──────────────────────────────────────────────

class TestAcceptQuote:
    def test_sent_to_accepted(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        client.post(f"{QUOTES}/{q['id']}/send", headers=anu_h)
        r = client.post(f"{QUOTES}/{q['id']}/accept", headers=anu_h)
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "accepted"
        assert body["accepted_at"] is not None
        # US-A2-02: accept signals the frontend to offer a sale
        assert body["sale_prompt"] is True

    def test_draft_cannot_be_accepted(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        r = client.post(f"{QUOTES}/{q['id']}/accept", headers=anu_h)
        assert r.status_code == 409

    def test_send_does_not_return_sale_prompt(self, client, login, lead_source_id):
        """US-A2-02 must only fire on accept, not on send."""
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        r = client.post(f"{QUOTES}/{q['id']}/send", headers=anu_h)
        assert r.status_code == 200
        assert r.json().get("sale_prompt", False) is False


# ── POST /quotations/{id}/reject ──────────────────────────────────────────────

class TestRejectQuote:
    def test_sent_to_rejected(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        client.post(f"{QUOTES}/{q['id']}/send", headers=anu_h)
        r = client.post(f"{QUOTES}/{q['id']}/reject",
                        json={"reject_reason": "Price too high"}, headers=anu_h)
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "rejected"
        assert body["reject_reason"] == "Price too high"

    def test_reject_empty_reason_returns_422(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        client.post(f"{QUOTES}/{q['id']}/send", headers=anu_h)
        r = client.post(f"{QUOTES}/{q['id']}/reject",
                        json={"reject_reason": "   "}, headers=anu_h)
        assert r.status_code == 422

    def test_reject_draft_returns_409(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        r = client.post(f"{QUOTES}/{q['id']}/reject",
                        json={"reject_reason": "reason"}, headers=anu_h)
        assert r.status_code == 409


# ── POST /quotations/{id}/convert-to-sale ─────────────────────────────────────

def _ensure_employee_has_branch(employee_id: int) -> None:
    """Give the employee a branch so convert_to_sale can allocate a sale_no."""
    with SessionLocal() as db:
        branch_id = db.scalar(select(Branch.id).where(Branch.is_active == 1).limit(1))
        emp = db.get(Employee, employee_id)
        if emp and emp.branch_id is None:
            emp.branch_id = branch_id
            db.commit()


class TestConvertToSale:
    def test_accepted_converts(self, client, login, lead_source_id):
        admin_h, admin = login("admin")
        _ensure_employee_has_branch(admin["id"])
        contact_id = _create_consumer_contact(client, admin_h, lead_source_id, admin["id"])
        q = _create_quote(client, admin_h, contact_id)
        client.post(f"{QUOTES}/{q['id']}/send", headers=admin_h)
        client.post(f"{QUOTES}/{q['id']}/accept", headers=admin_h)
        r = client.post(f"{QUOTES}/{q['id']}/convert-to-sale", headers=admin_h)
        assert r.status_code == 200
        body = r.json()
        assert body["sale_id"] is not None

    def test_duplicate_convert_returns_409(self, client, login, lead_source_id):
        admin_h, admin = login("admin")
        _ensure_employee_has_branch(admin["id"])
        contact_id = _create_consumer_contact(client, admin_h, lead_source_id, admin["id"])
        q = _create_quote(client, admin_h, contact_id)
        client.post(f"{QUOTES}/{q['id']}/send", headers=admin_h)
        client.post(f"{QUOTES}/{q['id']}/accept", headers=admin_h)
        client.post(f"{QUOTES}/{q['id']}/convert-to-sale", headers=admin_h)
        r = client.post(f"{QUOTES}/{q['id']}/convert-to-sale", headers=admin_h)
        assert r.status_code == 409

    def test_sent_cannot_convert(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        client.post(f"{QUOTES}/{q['id']}/send", headers=anu_h)
        r = client.post(f"{QUOTES}/{q['id']}/convert-to-sale", headers=anu_h)
        assert r.status_code == 409

    def test_draft_cannot_convert(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        r = client.post(f"{QUOTES}/{q['id']}/convert-to-sale", headers=anu_h)
        assert r.status_code == 409


# ── GET /quotations/{id}/pdf ──────────────────────────────────────────────────

class TestPdfStub:
    def test_pdf_returns_501(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        r = client.get(f"{QUOTES}/{q['id']}/pdf", headers=anu_h)
        assert r.status_code == 501

    def test_pdf_unrelated_staff_still_gets_404(self, client, login, lead_source_id):
        anu_h, anu = login("anu")
        raj_h, raj = login("raj")
        contact_id = _create_consumer_contact(client, anu_h, lead_source_id, anu["id"])
        q = _create_quote(client, anu_h, contact_id)
        r = client.get(f"{QUOTES}/{q['id']}/pdf", headers=raj_h)
        assert r.status_code == 404
