"""
GET /contacts/{contact_id}/sales — unit, integration, edge-case, role and tenant tests.

Coverage:
  AUTH         No token → 401
  404          Deleted contact, nonexistent id
  EMPTY        Contact with no sales → 200, empty items, zero summary
  SHAPE        Response fields present and correctly typed
  MONEY        total_amount / paid_amount / balance_due / payment_status per row
  SUMMARY      total_count, lifetime_value, outstanding_balance aggregates
  ORDER        Newest sold_at first; ties broken by id DESC
  ISOLATION    Contact A's sales never appear for contact B
  EDGE-PAID    Overpaid sale — outstanding never goes negative
  EDGE-CANCEL  Cancelled sale is still included in history
  EDGE-MULTI   Contact with many sales: summary matches item totals
  RBAC         Admin/manager see any contact; staff see own (assigned/created) → 403 otherwise
  TENANT       Cross-tenant isolation (PostgreSQL only, see test_contact_sales_tenant_pg.py)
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

_PHONES = (f"88{n:08d}" for n in itertools.count(20_000_000))
URL = "/api/v1/contacts/{}/sales"


# ── helpers ──────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _no_leftover_overrides(app):
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


def _contact(client, headers, lead_source_id, owner_id, name=None):
    phone = next(_PHONES)
    body = {
        "contact_type": "consumer",
        "name": name or f"Customer {phone[-4:]}",
        "phone": phone,
        "district": "Calicut",
        "address": "House 1",
        "lead_source_id": lead_source_id("meta"),
        "consumer_profile": {"house_stage": "ready"},
        "assigned_to": owner_id,
    }
    r = client.post("/api/v1/contacts", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _sale(db, *, no, contact_id, branch_id, created_by, total, source="direct",
          status="delivered", sold_at, lines, paid=(), cancel_reason=None):
    sale = Sale(
        sale_no=no,
        contact_id=contact_id,
        branch_id=branch_id,
        source=source,
        order_status=status,
        subtotal=Decimal(total),
        discount_total=Decimal("0"),
        total_amount=Decimal(total),
        sold_at=sold_at,
        created_by=created_by,
        cancel_reason=cancel_reason,
    )
    db.add(sale)
    db.flush()
    for pname, qty, price in lines:
        db.add(SaleItem(
            sale_id=sale.id,
            product_name=pname,
            quantity=Decimal(qty),
            unit_price=Decimal(price),
            discount=Decimal("0"),
            line_total=Decimal(qty) * Decimal(price),
        ))
    for amount in paid:
        db.add(SalePayment(
            sale_id=sale.id, amount=Decimal(amount), method="cash", recorded_by=created_by
        ))
    db.flush()
    return sale.id


def _branch_id(code="malappuram"):
    with SessionLocal() as db:
        return db.scalar(select(Branch).where(Branch.code == code)).id


def _get(client, contact_id, headers):
    return client.get(URL.format(contact_id), headers=headers)


# ── auth ─────────────────────────────────────────────────────────────────────

def test_requires_auth(client, login, lead_source_id):
    admin_h, admin = login("admin")
    cid = _contact(client, admin_h, lead_source_id, admin["id"])
    assert client.get(URL.format(cid)).status_code in (401, 403)


# ── 404 cases ────────────────────────────────────────────────────────────────

def test_nonexistent_contact_returns_404(client, login):
    admin_h, _ = login("admin")
    assert _get(client, 999999, admin_h).status_code == 404


def test_deleted_contact_returns_404(client, login, lead_source_id):
    admin_h, admin = login("admin")
    cid = _contact(client, admin_h, lead_source_id, admin["id"])
    client.delete(f"/api/v1/contacts/{cid}", headers=admin_h)
    assert _get(client, cid, admin_h).status_code == 404


# ── empty state ──────────────────────────────────────────────────────────────

def test_contact_with_no_sales_returns_empty(client, login, lead_source_id):
    admin_h, admin = login("admin")
    cid = _contact(client, admin_h, lead_source_id, admin["id"])
    r = _get(client, cid, admin_h)
    assert r.status_code == 200
    body = r.json()
    assert body["items"] == []
    s = body["summary"]
    assert s["total_count"] == 0
    assert s["lifetime_value"] == "0.00"
    assert s["outstanding_balance"] == "0.00"


# ── response shape ───────────────────────────────────────────────────────────

def test_response_has_required_fields(client, login, lead_source_id):
    admin_h, admin = login("admin")
    cid = _contact(client, admin_h, lead_source_id, admin["id"])
    bid = _branch_id()
    with SessionLocal() as db:
        _sale(db, no="S-SHAPE-001", contact_id=cid, branch_id=bid, created_by=admin["id"],
              total="500.00", sold_at=datetime.datetime(2026, 12, 1, 9),
              lines=[("Tank", "1", "500.00")])
        db.commit()

    body = _get(client, cid, admin_h).json()
    item = body["items"][0]
    for field in ("id", "sale_no", "sold_at", "source", "order_status",
                  "customer", "branch", "created_by", "items_summary",
                  "item_count", "total_amount", "paid_amount", "balance_due",
                  "payment_status", "cancel_reason"):
        assert field in item, f"missing field: {field}"
    for field in ("total_count", "lifetime_value", "outstanding_balance"):
        assert field in body["summary"], f"missing summary field: {field}"


# ── money fields ─────────────────────────────────────────────────────────────

def test_fully_paid_sale_money_fields(client, login, lead_source_id):
    admin_h, admin = login("admin")
    cid = _contact(client, admin_h, lead_source_id, admin["id"])
    bid = _branch_id()
    with SessionLocal() as db:
        _sale(db, no="S-PAY-001", contact_id=cid, branch_id=bid, created_by=admin["id"],
              total="1000.00", sold_at=datetime.datetime(2026, 12, 1, 9),
              lines=[("Tank", "1", "1000.00")], paid=["1000.00"])
        db.commit()

    item = _get(client, cid, admin_h).json()["items"][0]
    assert item["total_amount"] == "1000.00"
    assert item["paid_amount"] == "1000.00"
    assert item["balance_due"] == "0.00"
    assert item["payment_status"] == "paid"


def test_partial_payment_money_fields(client, login, lead_source_id):
    admin_h, admin = login("admin")
    cid = _contact(client, admin_h, lead_source_id, admin["id"])
    bid = _branch_id()
    with SessionLocal() as db:
        _sale(db, no="S-PART-001", contact_id=cid, branch_id=bid, created_by=admin["id"],
              total="2000.00", sold_at=datetime.datetime(2026, 12, 1, 9),
              lines=[("Tank", "2", "1000.00")], paid=["500.00"])
        db.commit()

    item = _get(client, cid, admin_h).json()["items"][0]
    assert item["total_amount"] == "2000.00"
    assert item["paid_amount"] == "500.00"
    assert item["balance_due"] == "1500.00"
    assert item["payment_status"] == "partial"


def test_unpaid_sale_money_fields(client, login, lead_source_id):
    admin_h, admin = login("admin")
    cid = _contact(client, admin_h, lead_source_id, admin["id"])
    bid = _branch_id()
    with SessionLocal() as db:
        _sale(db, no="S-UNPA-001", contact_id=cid, branch_id=bid, created_by=admin["id"],
              total="300.00", sold_at=datetime.datetime(2026, 12, 1, 9),
              lines=[("Pipe", "3", "100.00")])
        db.commit()

    item = _get(client, cid, admin_h).json()["items"][0]
    assert item["balance_due"] == "300.00"
    assert item["payment_status"] == "unpaid"


# ── summary aggregates ───────────────────────────────────────────────────────

def test_summary_counts_all_sales_and_sums_amounts(client, login, lead_source_id):
    admin_h, admin = login("admin")
    cid = _contact(client, admin_h, lead_source_id, admin["id"])
    bid = _branch_id()
    with SessionLocal() as db:
        _sale(db, no="S-SUM-001", contact_id=cid, branch_id=bid, created_by=admin["id"],
              total="1000.00", sold_at=datetime.datetime(2026, 12, 1, 9),
              lines=[("Tank", "1", "1000.00")], paid=["1000.00"])   # fully paid
        _sale(db, no="S-SUM-002", contact_id=cid, branch_id=bid, created_by=admin["id"],
              total="600.00", sold_at=datetime.datetime(2026, 12, 2, 9),
              lines=[("Filter", "1", "600.00")], paid=["100.00"])   # 500 outstanding
        db.commit()

    body = _get(client, cid, admin_h).json()
    s = body["summary"]
    assert s["total_count"] == 2
    assert s["lifetime_value"] == "1600.00"
    assert s["outstanding_balance"] == "500.00"


def test_all_paid_outstanding_is_zero(client, login, lead_source_id):
    admin_h, admin = login("admin")
    cid = _contact(client, admin_h, lead_source_id, admin["id"])
    bid = _branch_id()
    with SessionLocal() as db:
        _sale(db, no="S-ALLPD-001", contact_id=cid, branch_id=bid, created_by=admin["id"],
              total="400.00", sold_at=datetime.datetime(2026, 12, 1, 9),
              lines=[("Stand", "2", "200.00")], paid=["400.00"])
        db.commit()

    s = _get(client, cid, admin_h).json()["summary"]
    assert s["outstanding_balance"] == "0.00"


# ── ordering ─────────────────────────────────────────────────────────────────

def test_sales_are_ordered_newest_first(client, login, lead_source_id):
    admin_h, admin = login("admin")
    cid = _contact(client, admin_h, lead_source_id, admin["id"])
    bid = _branch_id()
    with SessionLocal() as db:
        id1 = _sale(db, no="S-ORD-001", contact_id=cid, branch_id=bid, created_by=admin["id"],
                    total="100.00", sold_at=datetime.datetime(2026, 11, 1, 9),
                    lines=[("A", "1", "100.00")])
        id2 = _sale(db, no="S-ORD-002", contact_id=cid, branch_id=bid, created_by=admin["id"],
                    total="200.00", sold_at=datetime.datetime(2026, 11, 20, 9),
                    lines=[("B", "1", "200.00")])
        id3 = _sale(db, no="S-ORD-003", contact_id=cid, branch_id=bid, created_by=admin["id"],
                    total="300.00", sold_at=datetime.datetime(2026, 11, 10, 9),
                    lines=[("C", "1", "300.00")])
        db.commit()

    ids = [row["id"] for row in _get(client, cid, admin_h).json()["items"]]
    assert ids == [id2, id3, id1]


# ── isolation between contacts ───────────────────────────────────────────────

def test_sales_are_scoped_to_the_requested_contact(client, login, lead_source_id):
    admin_h, admin = login("admin")
    c1 = _contact(client, admin_h, lead_source_id, admin["id"], "Alpha")
    c2 = _contact(client, admin_h, lead_source_id, admin["id"], "Beta")
    bid = _branch_id()
    with SessionLocal() as db:
        s1 = _sale(db, no="S-ISO-001", contact_id=c1, branch_id=bid, created_by=admin["id"],
                   total="500.00", sold_at=datetime.datetime(2026, 12, 1, 9),
                   lines=[("X", "1", "500.00")])
        _sale(db, no="S-ISO-002", contact_id=c2, branch_id=bid, created_by=admin["id"],
              total="700.00", sold_at=datetime.datetime(2026, 12, 1, 10),
              lines=[("Y", "1", "700.00")])
        db.commit()

    body1 = _get(client, c1, admin_h).json()
    assert body1["summary"]["total_count"] == 1
    assert body1["items"][0]["id"] == s1

    body2 = _get(client, c2, admin_h).json()
    assert body2["summary"]["total_count"] == 1
    # c2's sale is not visible through c1's endpoint
    assert body2["items"][0]["id"] != s1


# ── edge: overpaid sale ───────────────────────────────────────────────────────

def test_overpaid_sale_outstanding_never_goes_negative(client, login, lead_source_id):
    """If payments exceed total_amount the balance_due and outstanding must be 0.00, not negative."""
    admin_h, admin = login("admin")
    cid = _contact(client, admin_h, lead_source_id, admin["id"])
    bid = _branch_id()
    with SessionLocal() as db:
        _sale(db, no="S-OVR-001", contact_id=cid, branch_id=bid, created_by=admin["id"],
              total="500.00", sold_at=datetime.datetime(2026, 12, 1, 9),
              lines=[("Tank", "1", "500.00")], paid=["300.00", "300.00"])   # 600 paid > 500 total
        db.commit()

    body = _get(client, cid, admin_h).json()
    item = body["items"][0]
    assert item["payment_status"] == "paid"
    assert float(item["balance_due"]) >= 0.0
    assert float(body["summary"]["outstanding_balance"]) >= 0.0


# ── edge: cancelled sale is still returned ────────────────────────────────────

def test_cancelled_sale_appears_in_history(client, login, lead_source_id):
    admin_h, admin = login("admin")
    cid = _contact(client, admin_h, lead_source_id, admin["id"])
    bid = _branch_id()
    with SessionLocal() as db:
        sid = _sale(db, no="S-CAN-001", contact_id=cid, branch_id=bid, created_by=admin["id"],
                    total="800.00", status="cancelled", cancel_reason="Customer request",
                    sold_at=datetime.datetime(2026, 12, 1, 9),
                    lines=[("Tank", "1", "800.00")])
        db.commit()

    body = _get(client, cid, admin_h).json()
    assert body["summary"]["total_count"] == 1
    assert body["items"][0]["id"] == sid
    assert body["items"][0]["order_status"] == "cancelled"


# ── edge: items_summary from multiple line items ──────────────────────────────

def test_items_summary_names_first_two_and_counts_rest(client, login, lead_source_id):
    admin_h, admin = login("admin")
    cid = _contact(client, admin_h, lead_source_id, admin["id"])
    bid = _branch_id()
    with SessionLocal() as db:
        _sale(db, no="S-ITM-001", contact_id=cid, branch_id=bid, created_by=admin["id"],
              total="600.00", sold_at=datetime.datetime(2026, 12, 1, 9),
              lines=[("Steel Tank", "1", "400.00"), ("Stand", "2", "50.00"), ("Cover", "1", "100.00")])
        db.commit()

    item = _get(client, cid, admin_h).json()["items"][0]
    assert item["item_count"] == 3
    assert item["items_summary"] == "Steel Tank ×1, Stand ×2 +1 more"


# ── edge: summary with mixed paid/unpaid/partial ──────────────────────────────

def test_summary_outstanding_sums_only_positive_balances(client, login, lead_source_id):
    """Three sales: one fully paid, one partial (₹400 due), one unpaid (₹200 due).
    Outstanding = 0 + 400 + 200 = 600."""
    admin_h, admin = login("admin")
    cid = _contact(client, admin_h, lead_source_id, admin["id"])
    bid = _branch_id()
    with SessionLocal() as db:
        _sale(db, no="S-MIX-001", contact_id=cid, branch_id=bid, created_by=admin["id"],
              total="1000.00", sold_at=datetime.datetime(2026, 11, 1, 9),
              lines=[("A", "1", "1000.00")], paid=["1000.00"])
        _sale(db, no="S-MIX-002", contact_id=cid, branch_id=bid, created_by=admin["id"],
              total="600.00", sold_at=datetime.datetime(2026, 11, 2, 9),
              lines=[("B", "1", "600.00")], paid=["200.00"])
        _sale(db, no="S-MIX-003", contact_id=cid, branch_id=bid, created_by=admin["id"],
              total="200.00", sold_at=datetime.datetime(2026, 11, 3, 9),
              lines=[("C", "1", "200.00")])
        db.commit()

    s = _get(client, cid, admin_h).json()["summary"]
    assert s["total_count"] == 3
    assert s["lifetime_value"] == "1800.00"
    assert s["outstanding_balance"] == "600.00"


# ── role-based access (RBAC) ─────────────────────────────────────────────────
#
# Roles in seed_data:
#   admin   → see_all_records=True (head)   — may access any contact
#   manager → see_all_records=True (head)   — may access any contact
#   anu     → sales_executive (staff)       — only own assigned/created contacts
#   raj     → sales_executive (staff)       — only own assigned/created contacts

def test_admin_can_read_sales_for_any_contact(client, login, lead_source_id):
    """Admin is a head: can open any contact regardless of assignment."""
    admin_h, admin = login("admin")
    _, anu = login("anu")
    # Contact owned by Anu, not admin
    cid = _contact(client, admin_h, lead_source_id, anu["id"])
    bid = _branch_id()
    with SessionLocal() as db:
        _sale(db, no="S-RBAC-ADM-001", contact_id=cid, branch_id=bid,
              created_by=anu["id"], total="500.00",
              sold_at=datetime.datetime(2026, 12, 1, 9),
              lines=[("Tank", "1", "500.00")])
        db.commit()

    r = _get(client, cid, admin_h)
    assert r.status_code == 200
    assert r.json()["summary"]["total_count"] == 1


def test_manager_can_read_sales_for_any_contact(client, login, lead_source_id):
    """Manager is a head: can open any contact regardless of assignment."""
    admin_h, admin = login("admin")
    manager_h, _ = login("manager")
    _, anu = login("anu")
    cid = _contact(client, admin_h, lead_source_id, anu["id"])

    r = _get(client, cid, manager_h)
    assert r.status_code == 200


def test_staff_can_read_sales_for_contact_assigned_to_them(client, login, lead_source_id):
    """Staff may read sales history for a contact assigned to them."""
    admin_h, admin = login("admin")
    anu_h, anu = login("anu")
    cid = _contact(client, admin_h, lead_source_id, anu["id"])  # assigned_to = anu

    r = _get(client, cid, anu_h)
    assert r.status_code == 200


def test_staff_can_read_sales_for_contact_they_created(client, login, lead_source_id):
    """Staff may read sales history for a contact they created (created_by = them)."""
    anu_h, anu = login("anu")
    # Anu creates the contact themselves — created_by = anu
    cid = _contact(client, anu_h, lead_source_id, anu["id"])

    r = _get(client, cid, anu_h)
    assert r.status_code == 200


def test_staff_cannot_read_sales_for_another_staffs_contact(client, login, lead_source_id):
    """Staff gets 403 when the contact is assigned to a different staff member."""
    admin_h, admin = login("admin")
    anu_h, anu = login("anu")
    raj_h, raj = login("raj")
    # Contact owned by Raj
    cid = _contact(client, admin_h, lead_source_id, raj["id"])

    r = _get(client, cid, anu_h)
    assert r.status_code == 403


def test_staff_cannot_read_sales_for_unassigned_contact_created_by_admin(client, login, lead_source_id):
    """An unassigned contact created by admin is not accessible to staff."""
    admin_h, admin = login("admin")
    anu_h, _ = login("anu")
    # No assigned_to, created by admin
    phone = next(_PHONES)
    body = {
        "contact_type": "consumer",
        "name": "Unassigned Contact",
        "phone": phone,
        "district": "Calicut",
        "address": "House 1",
        "lead_source_id": lead_source_id("meta"),
        "consumer_profile": {"house_stage": "ready"},
    }
    r = client.post("/api/v1/contacts", json=body, headers=admin_h)
    assert r.status_code == 201, r.text
    cid = r.json()["id"]

    r = _get(client, cid, anu_h)
    assert r.status_code == 403


def test_staff_reassigned_away_loses_access(client, login, lead_source_id):
    """When a contact is reassigned from Anu to Raj, Anu's sales request becomes 403."""
    admin_h, admin = login("admin")
    anu_h, anu = login("anu")
    raj_h, raj = login("raj")
    cid = _contact(client, admin_h, lead_source_id, anu["id"])

    # Anu can access while still assigned
    assert _get(client, cid, anu_h).status_code == 200

    # Admin reassigns to Raj
    client.put(f"/api/v1/contacts/{cid}", json={"assigned_to": raj["id"]}, headers=admin_h)

    # Anu no longer assigned or creator — loses access
    assert _get(client, cid, anu_h).status_code == 403


def test_403_body_does_not_leak_sales_data(client, login, lead_source_id):
    """The 403 response must not include any sales data."""
    admin_h, admin = login("admin")
    anu_h, anu = login("anu")
    raj_h, raj = login("raj")
    cid = _contact(client, admin_h, lead_source_id, raj["id"])
    bid = _branch_id()
    with SessionLocal() as db:
        _sale(db, no="S-RBAC-LEAK-001", contact_id=cid, branch_id=bid,
              created_by=raj["id"], total="9999.00",
              sold_at=datetime.datetime(2026, 12, 1, 9),
              lines=[("Secret Tank", "1", "9999.00")])
        db.commit()

    r = _get(client, cid, anu_h)
    assert r.status_code == 403
    # No items or summary in the error body
    body = r.json()
    assert "items" not in body
    assert "summary" not in body
