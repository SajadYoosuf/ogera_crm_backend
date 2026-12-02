"""
Foundation tests for the quotations module: access rules, expiry logic, and quote-number allocation.

No FastAPI app or live database is needed here. The quote-number tests use a minimal in-memory SQLite
engine with only the quote_sequences table — the same pattern as test_sales_foundation.py.
"""
import datetime
import sys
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

# SQLite compat: map BigInteger → INTEGER so autoincrement works.
@compiles(BigInteger, "sqlite")
def _bigint_as_int(type_, compiler, **kw):
    return "INTEGER"

from database import Base  # noqa: E402
from models.quote_sequence import QuoteSequence  # noqa: E402
from models.quotation import Quotation  # noqa: E402
from services.quote_access import (  # noqa: E402
    apply_quote_scope,
    can_act,
    can_edit,
    can_view,
    ensure_can_view,
    is_quote_head,
)
from services.quote_number import next_quote_no  # noqa: E402
from services.quote_service import _effective_status  # noqa: E402


# ── Helpers ───────────────────────────────────────────────────────────────────

def _emp(role, eid=1, branch_id=1):
    return SimpleNamespace(id=eid, branch_id=branch_id, _role_slug=role)


def _quote(status="draft", created_by=1, contact_id=10, valid_until=None, sale_id=None):
    q = SimpleNamespace(
        id=1,
        status=status,
        created_by=created_by,
        contact_id=contact_id,
        valid_until=valid_until,
        sale_id=sale_id,
    )
    # Attach a minimal Quotation-like object so _effective_status works.
    return q


def _real_quote(status="draft", valid_until=None):
    """Return an object that _effective_status can inspect."""
    q = SimpleNamespace(status=status, valid_until=valid_until)
    return q


# ── Expiry derivation ─────────────────────────────────────────────────────────

def test_effective_status_draft():
    q = _real_quote("draft")
    assert _effective_status(q) == "draft"


def test_effective_status_sent_not_expired():
    tomorrow = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)).date()
    q = _real_quote("sent", valid_until=tomorrow)
    assert _effective_status(q) == "sent"


def test_effective_status_sent_no_valid_until():
    q = _real_quote("sent", valid_until=None)
    assert _effective_status(q) == "sent"


def test_effective_status_expired():
    yesterday = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)).date()
    q = _real_quote("sent", valid_until=yesterday)
    assert _effective_status(q) == "expired"


def test_effective_status_accepted_ignores_valid_until():
    # An accepted quote with valid_until in the past must still report "accepted".
    yesterday = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)).date()
    q = _real_quote("accepted", valid_until=yesterday)
    assert _effective_status(q) == "accepted"


def test_effective_status_rejected_not_expired():
    yesterday = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)).date()
    q = _real_quote("rejected", valid_until=yesterday)
    assert _effective_status(q) == "rejected"


# ── is_quote_head ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("role", ["admin", "manager"])
def test_is_quote_head_true(role):
    assert is_quote_head(_emp(role)) is True


@pytest.mark.parametrize("role", ["sales_executive", "staff", "viewer", None])
def test_is_quote_head_false(role):
    assert is_quote_head(_emp(role)) is False


# ── can_view ──────────────────────────────────────────────────────────────────

class _FakeDb:
    """Minimal DB stub for access checks that calls Contact.assigned_to lookup."""

    def __init__(self, assigned_emp_id=None):
        self._assigned = assigned_emp_id

    def scalar(self, stmt):
        # Mimic: "is employee X assigned to contact Y?"
        # Return a truthy contact id when assigned, None otherwise.
        return 1 if self._assigned is not None else None


def test_can_view_head_always_true():
    db = _FakeDb(assigned_emp_id=None)
    quote = _quote(created_by=99, contact_id=5)
    assert can_view(db, _emp("admin"), quote) is True
    assert can_view(db, _emp("manager"), quote) is True


def test_can_view_staff_as_creator():
    db = _FakeDb(assigned_emp_id=None)
    quote = _quote(created_by=1)
    assert can_view(db, _emp("sales_executive", eid=1), quote) is True


def test_can_view_staff_assigned_contact():
    db = _FakeDb(assigned_emp_id=1)
    quote = _quote(created_by=99, contact_id=5)
    assert can_view(db, _emp("sales_executive", eid=1), quote) is True


def test_can_view_staff_unrelated_denied():
    db = _FakeDb(assigned_emp_id=None)
    quote = _quote(created_by=99, contact_id=5)
    assert can_view(db, _emp("sales_executive", eid=1), quote) is False


# ── can_edit ──────────────────────────────────────────────────────────────────

def test_can_edit_requires_draft_status():
    db = _FakeDb(assigned_emp_id=None)
    # Head user cannot edit a sent quote.
    for status in ("sent", "accepted", "rejected", "deleted"):
        quote = _quote(status=status, created_by=1)
        assert can_edit(db, _emp("admin", eid=1), quote) is False


def test_can_edit_draft_allowed_for_creator():
    db = _FakeDb(assigned_emp_id=None)
    quote = _quote(status="draft", created_by=1)
    assert can_edit(db, _emp("sales_executive", eid=1), quote) is True


# ── can_act ───────────────────────────────────────────────────────────────────

def test_can_act_mirrors_can_view():
    db = _FakeDb(assigned_emp_id=None)
    quote = _quote(created_by=1)
    emp = _emp("sales_executive", eid=1)
    assert can_act(db, emp, quote) == can_view(db, emp, quote)


# ── ensure_can_view raises 404 not 403 ───────────────────────────────────────

def test_ensure_can_view_raises_404_for_unrelated_staff():
    db = _FakeDb(assigned_emp_id=None)
    quote = _quote(created_by=99, contact_id=5)
    with pytest.raises(HTTPException) as exc:
        ensure_can_view(db, _emp("sales_executive", eid=1), quote)
    assert exc.value.status_code == 404


def test_ensure_can_view_does_not_raise_for_head():
    db = _FakeDb(assigned_emp_id=None)
    quote = _quote(created_by=99, contact_id=5)
    ensure_can_view(db, _emp("admin"), quote)  # must not raise


# ── apply_quote_scope ─────────────────────────────────────────────────────────

def test_apply_quote_scope_head_no_filter():
    from sqlalchemy import select as sa_select
    stmt = sa_select(Quotation)
    head = _emp("admin")
    result = apply_quote_scope(stmt, head, _FakeDb())
    compiled = str(result.compile())
    assert "WHERE" not in compiled


def test_apply_quote_scope_staff_adds_or_clause():
    from sqlalchemy import select as sa_select
    stmt = sa_select(Quotation)
    staff = _emp("sales_executive", eid=3)
    result = apply_quote_scope(stmt, staff, _FakeDb())
    compiled = str(result.compile())
    assert "WHERE" in compiled
    assert "created_by" in compiled


# ── quote_number allocation (SQLite) ─────────────────────────────────────────

@pytest.fixture()
def seq_session():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _no_fk(dbapi_conn, _):
        dbapi_conn.execute("PRAGMA foreign_keys=OFF")

    Base.metadata.create_all(engine, tables=[QuoteSequence.__table__])
    with Session(engine) as db:
        yield db
    engine.dispose()


def test_next_quote_no_first_call_format(seq_session):
    no = next_quote_no(seq_session, 2026)
    assert no == "QT-2026-0001"
    seq_session.commit()


def test_next_quote_no_increments(seq_session):
    n1 = next_quote_no(seq_session, 2026)
    seq_session.commit()
    n2 = next_quote_no(seq_session, 2026)
    seq_session.commit()
    assert n1 == "QT-2026-0001"
    assert n2 == "QT-2026-0002"


def test_next_quote_no_different_years_independent(seq_session):
    a = next_quote_no(seq_session, 2025)
    seq_session.commit()
    b = next_quote_no(seq_session, 2026)
    seq_session.commit()
    assert a == "QT-2025-0001"
    assert b == "QT-2026-0001"


def test_next_quote_no_pads_to_four_digits(seq_session):
    for _ in range(9):
        next_quote_no(seq_session, 2026)
        seq_session.commit()
    n = next_quote_no(seq_session, 2026)
    seq_session.commit()
    assert n == "QT-2026-0010"
