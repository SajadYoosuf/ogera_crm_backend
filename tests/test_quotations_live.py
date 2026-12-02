"""
End-to-end tests for /api/v1/quotations against a REAL running backend.

These tests are SKIPPED automatically unless the INTEGRATION_API_BASE environment variable
is set, e.g.:

    INTEGRATION_API_BASE=http://127.0.0.1:8000 pytest tests/test_quotations_live.py -v

They require:
  - The backend running (`uvicorn main:app --reload`)
  - `migrations/006_quotations.sql` applied to the tenant schema
  - The standard seeded employees present (admin@example.com / Passw0rd!)
  - The 'won' and 'negotiation' pipeline stages seeded

They write real rows to the database. Use a development or staging DB, never production.

NOT collected by the main `pytest` suite (which uses SQLite). Run them separately.
"""
import itertools
import os
import re

import pytest
import requests

BASE = os.environ.get("INTEGRATION_API_BASE", "").rstrip("/")
QUOTES = f"{BASE}/api/v1/quotations"
CONTACTS = f"{BASE}/api/v1/contacts"
AUTH = f"{BASE}/api/v1/auth/login"
SALES = f"{BASE}/api/v1/sales"

MOBILE_APP = {"x-client-type": "mobile"}
PASSWORD = "Passw0rd!"

_PHONES = (f"98{n:08d}" for n in itertools.count(50_000_000))

pytestmark = pytest.mark.skipif(
    not BASE,
    reason="INTEGRATION_API_BASE not set — skipping live e2e tests",
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _login(key: str) -> dict:
    r = requests.post(AUTH, json={"email": f"{key}@example.com", "password": PASSWORD},
                      headers=MOBILE_APP)
    assert r.status_code == 200, f"Login failed for {key}: {r.text}"
    body = r.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["employee"]


def _next_phone():
    return next(_PHONES)


def _create_contact(headers, assigned_to_id, name="E2E Consumer"):
    body = {
        "contact_type": "consumer", "name": name, "phone": _next_phone(),
        "district": "Calicut", "address": "E2E House",
        "lead_source_id": _get_lead_source_id(headers),
        "consumer_profile": {"house_stage": "ready"},
        "assigned_to": assigned_to_id,
    }
    r = requests.post(CONTACTS, json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get_lead_source_id(headers) -> int:
    r = requests.get(f"{BASE}/api/v1/lead-sources", headers=headers)
    assert r.status_code == 200, r.text
    for src in r.json():
        if src.get("slug") == "meta":
            return src["id"]
    pytest.fail("No 'meta' lead source found — is the DB seeded?")


def _quote_body(contact_id):
    return {
        "contact_id": contact_id,
        "lead_id": None,
        "valid_until": None,
        "notes": "Live e2e test quote",
        "items": [
            {
                "product_id": None,
                "product_name": "Steel Tank 500L",
                "quantity": "1",
                "unit_price": "12000.00",
                "discount": "1000.00",
            }
        ],
    }


# ── E2E-01: Full lifecycle draft → sent → accepted → converted ────────────────

def test_full_lifecycle_draft_to_sale():
    admin_h, admin = _login("admin")
    contact_id = _create_contact(admin_h, admin["id"], "E2E Lifecycle")

    # Create
    r = requests.post(QUOTES, json=_quote_body(contact_id), headers=admin_h)
    assert r.status_code == 201, r.text
    q = r.json()
    assert re.match(r"QT-\d{4}-\d{4}", q["quote_no"])
    assert q["status"] == "draft"
    assert len(q["items"]) == 1
    assert float(q["total_amount"]) == 11000.0

    # Read back
    r = requests.get(f"{QUOTES}/{q['id']}", headers=admin_h)
    assert r.status_code == 200
    assert r.json()["id"] == q["id"]

    # Send
    r = requests.post(f"{QUOTES}/{q['id']}/send", headers=admin_h)
    assert r.status_code == 200
    assert r.json()["status"] == "sent"
    assert r.json()["sent_at"] is not None

    # Accept
    r = requests.post(f"{QUOTES}/{q['id']}/accept", headers=admin_h)
    assert r.status_code == 200
    q_accepted = r.json()
    assert q_accepted["status"] == "accepted"
    assert q_accepted["accepted_at"] is not None

    # Convert to sale
    r = requests.post(f"{QUOTES}/{q['id']}/convert-to-sale", headers=admin_h)
    assert r.status_code == 200
    q_final = r.json()
    assert q_final["sale_id"] is not None

    # Verify the sale exists (if we have a sales endpoint)
    sale_id = q_final["sale_id"]
    r = requests.get(f"{SALES}/{sale_id}", headers=admin_h)
    assert r.status_code == 200
    sale = r.json()
    assert float(sale["total_amount"]) == 11000.0


# ── E2E-02: Rejection path ────────────────────────────────────────────────────

def test_rejection_path():
    admin_h, admin = _login("admin")
    contact_id = _create_contact(admin_h, admin["id"], "E2E Rejection")

    r = requests.post(QUOTES, json=_quote_body(contact_id), headers=admin_h)
    assert r.status_code == 201, r.text
    q = r.json()

    requests.post(f"{QUOTES}/{q['id']}/send", headers=admin_h)
    r = requests.post(f"{QUOTES}/{q['id']}/reject",
                      json={"reject_reason": "Price above budget"}, headers=admin_h)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "rejected"
    assert body["reject_reason"] == "Price above budget"
    assert body["rejected_at"] is not None

    # Verify via GET
    r = requests.get(f"{QUOTES}/{q['id']}", headers=admin_h)
    assert r.status_code == 200
    assert r.json()["status"] == "rejected"


# ── E2E-03: Soft-delete ───────────────────────────────────────────────────────

def test_soft_delete():
    admin_h, admin = _login("admin")
    contact_id = _create_contact(admin_h, admin["id"], "E2E Delete")

    r = requests.post(QUOTES, json=_quote_body(contact_id), headers=admin_h)
    assert r.status_code == 201, r.text
    q = r.json()

    # Delete
    r = requests.delete(f"{QUOTES}/{q['id']}", headers=admin_h)
    assert r.status_code == 200
    assert r.json()["status"] == "deleted"

    # Should now be 404
    r = requests.get(f"{QUOTES}/{q['id']}", headers=admin_h)
    assert r.status_code == 404

    # Should not appear in list
    r = requests.get(QUOTES, headers=admin_h)
    ids = [item["id"] for item in r.json()["items"]]
    assert q["id"] not in ids


# ── E2E-04: Expiry derived field ──────────────────────────────────────────────

def test_expiry_derived_field():
    import datetime

    admin_h, admin = _login("admin")
    contact_id = _create_contact(admin_h, admin["id"], "E2E Expiry")

    # Create with valid_until = yesterday
    yesterday = (datetime.datetime.utcnow() - datetime.timedelta(days=1)).date().isoformat()
    body = _quote_body(contact_id)
    body["valid_until"] = yesterday

    r = requests.post(QUOTES, json=body, headers=admin_h)
    assert r.status_code == 201, r.text
    q = r.json()

    # Send it (makes it expire immediately since valid_until is in the past)
    r = requests.post(f"{QUOTES}/{q['id']}/send", headers=admin_h)
    assert r.status_code == 200

    # GET should return expired
    r = requests.get(f"{QUOTES}/{q['id']}", headers=admin_h)
    assert r.status_code == 200
    assert r.json()["status"] == "expired"

    # List with status=expired should include it
    r = requests.get(f"{QUOTES}?status=expired", headers=admin_h)
    assert r.status_code == 200
    ids = [item["id"] for item in r.json()["items"]]
    assert q["id"] in ids


# ── E2E-05: Staff isolation ───────────────────────────────────────────────────

def test_staff_isolation():
    anu_h, anu = _login("anu")
    raj_h, raj = _login("raj")

    # anu creates a quote for their own contact
    contact_id = _create_contact(anu_h, anu["id"], "E2E Anu Contact")
    r = requests.post(QUOTES, json=_quote_body(contact_id), headers=anu_h)
    assert r.status_code == 201, r.text
    q = r.json()

    # raj cannot read it
    r = requests.get(f"{QUOTES}/{q['id']}", headers=raj_h)
    assert r.status_code == 404

    # raj cannot send, accept, reject it
    r = requests.post(f"{QUOTES}/{q['id']}/send", headers=raj_h)
    assert r.status_code == 404

    # raj's list should not include anu's quote
    r = requests.get(QUOTES, headers=raj_h)
    assert r.status_code == 200
    ids = [item["id"] for item in r.json()["items"]]
    assert q["id"] not in ids


# ── E2E-06: PDF stub ──────────────────────────────────────────────────────────

def test_pdf_returns_501():
    admin_h, admin = _login("admin")
    contact_id = _create_contact(admin_h, admin["id"], "E2E PDF")
    r = requests.post(QUOTES, json=_quote_body(contact_id), headers=admin_h)
    assert r.status_code == 201, r.text
    q = r.json()
    r = requests.get(f"{QUOTES}/{q['id']}/pdf", headers=admin_h)
    assert r.status_code == 501
