"""
Service-layer tests for quotations — business logic in services/quote_service.py.

Uses an in-memory SQLite engine with all tables needed: quotations, quotation_items,
quote_sequences, contacts, employees, roles, pipeline_stages, lead_stage_log, record_logs,
sale_sequences, sales, sale_items. No FastAPI or HTTP layer.

SQLite does not enforce foreign keys here (PRAGMA foreign_keys=OFF), which is correct
for this layer's purpose: we test the Python logic, not the DB constraints.
"""
import datetime
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from isolation import isolate  # noqa: E402

isolate()

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import BigInteger, create_engine, event, select  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402
from sqlalchemy.dialects.postgresql import ARRAY, JSONB  # noqa: E402


@compiles(BigInteger, "sqlite")
def _bigint_as_int(type_, compiler, **kw):
    return "INTEGER"


@compiles(ARRAY, "sqlite")
def _array_as_text(type_, compiler, **kw):
    return "TEXT"


@compiles(JSONB, "sqlite")
def _jsonb_as_json(type_, compiler, **kw):
    return "JSON"


from database import Base  # noqa: E402
from models.branch import Branch  # noqa: E402
from models.contact import Contact  # noqa: E402
from models.employee import Employee  # noqa: E402
from models.lead_stage import LeadStage  # noqa: E402
from models.pipeline_stage import PipelineStage  # noqa: E402
from models.quotation import Quotation  # noqa: E402
from models.quotation_item import QuotationItem  # noqa: E402
from models.quote_sequence import QuoteSequence  # noqa: E402
from models.role import Role  # noqa: E402
from models.sale import Sale  # noqa: E402
from models.sale_item import SaleItem  # noqa: E402
from models.sale_sequence import SaleSequence  # noqa: E402
from services.quote_service import (  # noqa: E402
    accept_quote,
    build_quote_response,
    convert_to_sale,
    create_quote,
    delete_quote,
    get_quote,
    list_quotes,
    reject_quote,
    send_quote,
    update_quote,
)

UTC = datetime.timezone.utc


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture()
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _no_fk(dbapi_conn, _):
        dbapi_conn.execute("PRAGMA foreign_keys=OFF")

    # SQLite doesn't support the "public" schema; map it to None (same as conftest.py).
    engine.update_execution_options(schema_translate_map={"public": None})
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        _seed(session)
        yield session
    engine.dispose()


def _seed(db: Session) -> None:
    """Minimal seed: roles, branch, two employees, pipeline stages, one consumer contact."""
    admin_role = Role(id=1, slug="admin", name="Admin", see_all_records=True, permissions={})
    staff_role = Role(id=2, slug="sales_executive", name="Sales Executive", see_all_records=False, permissions={})
    db.add_all([admin_role, staff_role])
    db.flush()

    branch = Branch(id=1, code="main", name="Main Branch", is_active=True)
    db.add(branch)
    db.flush()

    admin_emp = Employee(id=1, name="Admin User", email="admin@t.com",
                         password_hash="x", role_id=1, branch_id=1)
    staff_emp = Employee(id=2, name="Staff User", email="staff@t.com",
                         password_hash="x", role_id=2, branch_id=1)
    db.add_all([admin_emp, staff_emp])
    db.flush()

    # Pipeline stages required by accept/reject
    for idx, (slug, name, ctype) in enumerate([
        ("won", "Won", "consumer"),
        ("negotiation", "Negotiation", "consumer"),
        ("new_lead", "New Lead", "consumer"),
    ]):
        db.add(PipelineStage(slug=slug, name=name, contact_type=ctype, is_active=1, order=idx))
    db.flush()

    contact = Contact(
        id=10, name="Test Consumer", phone="9876543210", contact_type="consumer",
        created_by=2, assigned_to=2, branch_id=1,
    )
    db.add(contact)

    partner_contact = Contact(
        id=11, name="Test Partner", phone="9876543211", contact_type="professional",
        created_by=2, assigned_to=2, branch_id=1,
    )
    db.add(partner_contact)
    db.commit()


def _make_emp(role_slug, eid=1, branch_id=1):
    return SimpleNamespace(id=eid, branch_id=branch_id, _role_slug=role_slug)


def _make_body(**overrides):
    defaults = dict(
        contact_id=10,
        lead_id=None,
        valid_until=None,
        notes=None,
        items=[
            SimpleNamespace(
                product_id=None,
                product_name="Steel Tank 300L",
                quantity=Decimal("2"),
                unit_price=Decimal("5000.00"),
                discount=Decimal("0"),
            )
        ],
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _create_draft(db, role="admin", eid=1) -> Quotation:
    emp = _make_emp(role, eid=eid)
    body = _make_body()
    return create_quote(db, emp, body)


# ── create_quote ──────────────────────────────────────────────────────────────

def test_create_quote_happy_path(db):
    emp = _make_emp("admin", eid=1)
    body = _make_body()
    quote = create_quote(db, emp, body)
    assert quote.id is not None
    assert quote.status == "draft"
    assert quote.quote_no.startswith("QT-")
    assert len(quote.items) == 1
    assert quote.total_amount == Decimal("10000.00")


def test_create_quote_allocates_sequential_numbers(db):
    emp = _make_emp("admin", eid=1)
    q1 = create_quote(db, emp, _make_body())
    q2 = create_quote(db, emp, _make_body())
    assert q1.quote_no != q2.quote_no
    # Both should end in sequential suffixes
    assert int(q1.quote_no.split("-")[-1]) + 1 == int(q2.quote_no.split("-")[-1])


def test_create_quote_no_items_raises_422(db):
    emp = _make_emp("admin", eid=1)
    with pytest.raises(HTTPException) as exc:
        create_quote(db, emp, _make_body(items=[]))
    assert exc.value.status_code == 422


def test_create_quote_non_consumer_contact_raises_422(db):
    emp = _make_emp("admin", eid=1)
    with pytest.raises(HTTPException) as exc:
        create_quote(db, emp, _make_body(contact_id=11))
    assert exc.value.status_code == 422
    assert "consumer" in exc.value.detail.lower()


def test_create_quote_missing_contact_raises_422(db):
    emp = _make_emp("admin", eid=1)
    with pytest.raises(HTTPException) as exc:
        create_quote(db, emp, _make_body(contact_id=9999))
    assert exc.value.status_code == 422


def test_create_quote_blank_product_name_raises_422(db):
    emp = _make_emp("admin", eid=1)
    bad_item = SimpleNamespace(
        product_id=None, product_name="  ", quantity=Decimal("1"),
        unit_price=Decimal("100"), discount=Decimal("0"),
    )
    with pytest.raises(HTTPException) as exc:
        create_quote(db, emp, _make_body(items=[bad_item]))
    assert exc.value.status_code == 422


def test_create_quote_discount_exceeds_price_raises_422(db):
    emp = _make_emp("admin", eid=1)
    bad_item = SimpleNamespace(
        product_id=None, product_name="Tank", quantity=Decimal("1"),
        unit_price=Decimal("100"), discount=Decimal("100.01"),
    )
    with pytest.raises(HTTPException) as exc:
        create_quote(db, emp, _make_body(items=[bad_item]))
    assert exc.value.status_code == 422


# ── update_quote ──────────────────────────────────────────────────────────────

def test_update_quote_replaces_items(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    new_item = SimpleNamespace(
        product_id=None, product_name="Fiber Tank 500L", quantity=Decimal("1"),
        unit_price=Decimal("8000.00"), discount=Decimal("500.00"),
    )
    body = SimpleNamespace(items=[new_item], notes=None, valid_until=None)
    updated = update_quote(db, emp, quote, body)
    assert len(updated.items) == 1
    assert updated.items[0].product_name == "Fiber Tank 500L"
    assert updated.total_amount == Decimal("7500.00")


def test_update_quote_notes_only(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    original_items_count = len(quote.items)
    body = SimpleNamespace(items=None, notes="Updated notes", valid_until=None)
    updated = update_quote(db, emp, quote, body)
    assert updated.notes == "Updated notes"
    assert len(updated.items) == original_items_count


def test_update_quote_valid_until(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    future = (datetime.datetime.now(UTC) + datetime.timedelta(days=30)).date()
    body = SimpleNamespace(items=None, notes=None, valid_until=future)
    updated = update_quote(db, emp, quote, body)
    assert updated.valid_until == future


# ── send_quote ────────────────────────────────────────────────────────────────

def test_send_quote_draft_to_sent(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    sent = send_quote(db, emp, quote)
    assert sent.status == "sent"
    assert sent.sent_at is not None


def test_send_quote_non_draft_raises_409(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    send_quote(db, emp, quote)  # sent now
    with pytest.raises(HTTPException) as exc:
        send_quote(db, emp, quote)
    assert exc.value.status_code == 409


# ── accept_quote ──────────────────────────────────────────────────────────────

def test_accept_quote_sent_to_accepted(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    send_quote(db, emp, quote)
    accepted = accept_quote(db, emp, quote)
    assert accepted.status == "accepted"
    assert accepted.accepted_at is not None
    # Contact must have a stage log entry for 'won'
    stage_logs = db.scalars(
        select(LeadStage).where(LeadStage.contact_id == 10).order_by(LeadStage.id.desc())
    ).all()
    assert any(True for log in stage_logs)  # at least one entry
    latest_stage = db.get(PipelineStage, stage_logs[0].stage_id)
    assert latest_stage.slug == "won"


def test_accept_quote_draft_raises_409(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    with pytest.raises(HTTPException) as exc:
        accept_quote(db, emp, quote)
    assert exc.value.status_code == 409


def test_accept_quote_expired_raises_409(db):
    emp = _make_emp("admin", eid=1)
    body = _make_body(valid_until=(datetime.datetime.now(UTC) - datetime.timedelta(days=1)).date())
    quote = create_quote(db, emp, body)
    send_quote(db, emp, quote)
    with pytest.raises(HTTPException) as exc:
        accept_quote(db, emp, quote)
    assert exc.value.status_code == 409
    assert "expired" in exc.value.detail.lower()


def test_accept_quote_rejected_raises_409(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    send_quote(db, emp, quote)
    reject_quote(db, emp, quote, "price too high")
    with pytest.raises(HTTPException) as exc:
        accept_quote(db, emp, quote)
    assert exc.value.status_code == 409


# ── reject_quote ──────────────────────────────────────────────────────────────

def test_reject_quote_sent_to_rejected(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    send_quote(db, emp, quote)
    rejected = reject_quote(db, emp, quote, "Price too high")
    assert rejected.status == "rejected"
    assert rejected.reject_reason == "Price too high"
    assert rejected.rejected_at is not None
    # Contact should have negotiation stage logged
    stage_logs = db.scalars(
        select(LeadStage).where(LeadStage.contact_id == 10).order_by(LeadStage.id.desc())
    ).all()
    latest_stage = db.get(PipelineStage, stage_logs[0].stage_id)
    assert latest_stage.slug == "negotiation"


def test_reject_quote_blank_reason_raises_422(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    send_quote(db, emp, quote)
    with pytest.raises(HTTPException) as exc:
        reject_quote(db, emp, quote, "  ")
    assert exc.value.status_code == 422


def test_reject_quote_draft_raises_409(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    with pytest.raises(HTTPException) as exc:
        reject_quote(db, emp, quote, "reason")
    assert exc.value.status_code == 409


def test_reject_quote_expired_raises_409(db):
    emp = _make_emp("admin", eid=1)
    body = _make_body(valid_until=(datetime.datetime.now(UTC) - datetime.timedelta(days=1)).date())
    quote = create_quote(db, emp, body)
    send_quote(db, emp, quote)
    with pytest.raises(HTTPException) as exc:
        reject_quote(db, emp, quote, "reason")
    assert exc.value.status_code == 409


# ── delete_quote ──────────────────────────────────────────────────────────────

def test_delete_quote_draft_to_deleted(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    deleted = delete_quote(db, emp, quote)
    assert deleted.status == "deleted"


def test_delete_quote_sent_raises_409(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    send_quote(db, emp, quote)
    with pytest.raises(HTTPException) as exc:
        delete_quote(db, emp, quote)
    assert exc.value.status_code == 409


def test_delete_quote_accepted_raises_409(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    send_quote(db, emp, quote)
    accept_quote(db, emp, quote)
    with pytest.raises(HTTPException) as exc:
        delete_quote(db, emp, quote)
    assert exc.value.status_code == 409


# ── convert_to_sale ───────────────────────────────────────────────────────────

def test_convert_to_sale_creates_sale_row(db):
    emp = _make_emp("admin", eid=1, branch_id=1)
    quote = _create_draft(db)
    send_quote(db, emp, quote)
    accept_quote(db, emp, quote)
    result = convert_to_sale(db, emp, quote)
    assert result.sale_id is not None
    sale = db.get(Sale, result.sale_id)
    assert sale is not None
    assert sale.total_amount == quote.total_amount
    # Sale items mirror quote items
    sale_items = db.scalars(select(SaleItem).where(SaleItem.sale_id == sale.id)).all()
    assert len(sale_items) == len(quote.items)
    assert sale_items[0].product_name == quote.items[0].product_name


def test_convert_to_sale_sale_no_format(db):
    emp = _make_emp("admin", eid=1, branch_id=1)
    quote = _create_draft(db)
    send_quote(db, emp, quote)
    accept_quote(db, emp, quote)
    convert_to_sale(db, emp, quote)
    sale = db.get(Sale, quote.sale_id)
    import re
    assert re.match(r"\d{4}-B\d{3}-\d{5}", sale.sale_no)


def test_convert_to_sale_non_accepted_raises_409(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    with pytest.raises(HTTPException) as exc:
        convert_to_sale(db, emp, quote)
    assert exc.value.status_code == 409


def test_convert_to_sale_sent_raises_409(db):
    emp = _make_emp("admin", eid=1)
    quote = _create_draft(db)
    send_quote(db, emp, quote)
    with pytest.raises(HTTPException) as exc:
        convert_to_sale(db, emp, quote)
    assert exc.value.status_code == 409


def test_convert_to_sale_already_converted_raises_409(db):
    emp = _make_emp("admin", eid=1, branch_id=1)
    quote = _create_draft(db)
    send_quote(db, emp, quote)
    accept_quote(db, emp, quote)
    convert_to_sale(db, emp, quote)
    with pytest.raises(HTTPException) as exc:
        convert_to_sale(db, emp, quote)
    assert exc.value.status_code == 409


def test_convert_to_sale_no_branch_raises_422(db):
    # Both contact.branch_id and employee.branch_id are None
    emp = _make_emp("admin", eid=1, branch_id=None)
    no_branch_contact = Contact(
        id=20, name="No Branch Consumer", phone="9000000099",
        contact_type="consumer", created_by=1, assigned_to=1, branch_id=None,
    )
    db.add(no_branch_contact)
    db.commit()
    body = _make_body(contact_id=20)
    quote = create_quote(db, emp, body)
    send_quote(db, emp, quote)
    accept_quote(db, emp, quote)
    with pytest.raises(HTTPException) as exc:
        convert_to_sale(db, emp, quote)
    assert exc.value.status_code == 422
    assert "branch" in exc.value.detail.lower()


# ── idempotent stage move ─────────────────────────────────────────────────────

def test_accept_quote_stage_move_is_idempotent(db):
    emp = _make_emp("admin", eid=1)
    q1 = _create_draft(db)
    send_quote(db, emp, q1)
    accept_quote(db, emp, q1)  # contact moves to 'won'

    q2 = create_quote(db, emp, _make_body())
    send_quote(db, emp, q2)
    accept_quote(db, emp, q2)  # already 'won' — should not add a duplicate log

    won_stage = db.scalar(select(PipelineStage).where(PipelineStage.slug == "won"))
    logs = db.scalars(
        select(LeadStage).where(
            LeadStage.contact_id == 10,
            LeadStage.stage_id == won_stage.id,
        )
    ).all()
    # Idempotent: only one 'won' entry even after two accepts
    assert len(logs) == 1


# ── list_quotes ───────────────────────────────────────────────────────────────

def test_list_quotes_staff_scope(db):
    admin = _make_emp("admin", eid=1)
    staff = _make_emp("sales_executive", eid=2)

    # Admin creates a quote for contact 10; staff is assigned to contact 10 (see seed)
    q_staff = create_quote(db, staff, _make_body())

    # Create a second contact assigned only to admin
    unrelated = Contact(
        id=30, name="Admin Only", phone="9700000001", contact_type="consumer",
        created_by=1, assigned_to=1, branch_id=1,
    )
    db.add(unrelated)
    db.commit()
    q_admin = create_quote(db, admin, _make_body(contact_id=30))

    # Staff can see q_staff (created by them), not q_admin
    staff_rows, staff_total = list_quotes(db, staff)
    staff_ids = [r["id"] for r in staff_rows]
    assert q_staff.id in staff_ids
    assert q_admin.id not in staff_ids

    # Admin sees both
    admin_rows, admin_total = list_quotes(db, admin)
    admin_ids = [r["id"] for r in admin_rows]
    assert q_staff.id in admin_ids
    assert q_admin.id in admin_ids


def test_list_quotes_status_filter(db):
    emp = _make_emp("admin", eid=1)
    draft = create_quote(db, emp, _make_body())
    sent_q = create_quote(db, emp, _make_body())
    send_quote(db, emp, sent_q)

    rows, total = list_quotes(db, emp, status="sent")
    statuses = {r["status"] for r in rows}
    assert statuses == {"sent"}


def test_list_quotes_deleted_excluded(db):
    emp = _make_emp("admin", eid=1)
    quote = create_quote(db, emp, _make_body())
    delete_quote(db, emp, quote)

    rows, total = list_quotes(db, emp)
    ids = [r["id"] for r in rows]
    assert quote.id not in ids


def test_list_quotes_expired_filter(db):
    emp = _make_emp("admin", eid=1)
    yesterday = (datetime.datetime.now(UTC) - datetime.timedelta(days=1)).date()
    tomorrow = (datetime.datetime.now(UTC) + datetime.timedelta(days=1)).date()

    exp_q = create_quote(db, emp, _make_body(valid_until=yesterday))
    send_quote(db, emp, exp_q)

    fresh_q = create_quote(db, emp, _make_body(valid_until=tomorrow))
    send_quote(db, emp, fresh_q)

    rows, _ = list_quotes(db, emp, status="expired")
    ids = [r["id"] for r in rows]
    assert exp_q.id in ids
    assert fresh_q.id not in ids


def test_list_quotes_pagination(db):
    emp = _make_emp("admin", eid=1)
    for _ in range(5):
        create_quote(db, emp, _make_body())

    page1, total = list_quotes(db, emp, page=1, limit=3)
    page2, _ = list_quotes(db, emp, page=2, limit=3)
    assert total >= 5
    assert len(page1) == 3
    # page2 has the remaining (at least 2 of 5)
    assert len(page2) >= 2
    # No overlap
    ids1 = {r["id"] for r in page1}
    ids2 = {r["id"] for r in page2}
    assert ids1.isdisjoint(ids2)


# ── build_quote_response ──────────────────────────────────────────────────────

def test_build_quote_response_includes_items(db):
    emp = _make_emp("admin", eid=1)
    quote = create_quote(db, emp, _make_body())
    resp = build_quote_response(db, quote)
    assert resp["id"] == quote.id
    assert resp["quote_no"] == quote.quote_no
    assert len(resp["items"]) == 1
    assert resp["items"][0]["product_name"] == "Steel Tank 300L"
    assert resp["status"] == "draft"


def test_build_quote_response_expired_status(db):
    emp = _make_emp("admin", eid=1)
    yesterday = (datetime.datetime.now(UTC) - datetime.timedelta(days=1)).date()
    body = _make_body(valid_until=yesterday)
    quote = create_quote(db, emp, body)
    send_quote(db, emp, quote)
    resp = build_quote_response(db, quote)
    assert resp["status"] == "expired"


def test_build_quote_response_contact_name(db):
    emp = _make_emp("admin", eid=1)
    quote = create_quote(db, emp, _make_body())
    resp = build_quote_response(db, quote)
    assert resp["contact_name"] == "Test Consumer"


def test_get_quote_returns_none_for_missing(db):
    assert get_quote(db, 9999) is None


def test_get_quote_returns_quote_for_valid_id(db):
    emp = _make_emp("admin", eid=1)
    quote = create_quote(db, emp, _make_body())
    fetched = get_quote(db, quote.id)
    assert fetched is not None
    assert fetched.id == quote.id
