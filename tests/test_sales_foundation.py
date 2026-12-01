"""
Foundation tests for the sales module: money rules, role scope, and the sales table models.

Money and scope tests need no database. The model tests use an in-memory SQLite engine with only
the four sales tables created (SQLite does not enforce foreign keys here, which is fine for these tests).
"""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from database import Base
from models.sale import Sale
from models.sale_item import SaleItem
from models.sale_payment import SalePayment
from models.sale_sequence import SaleSequence
from services.money import (
    balance_due,
    line_total,
    payment_status,
    sale_totals,
    to_money,
)
from services.sales_access import (
    apply_sales_scope,
    can_view_sale,
    ensure_can_edit_sale,
    ensure_can_view_sale,
    scope_clauses,
)


# ── money ────────────────────────────────────────────────────────────────────

def test_to_money_rounds_half_up_to_two_places():
    assert to_money("1.005") == Decimal("1.01")
    assert to_money("1.004") == Decimal("1.00")
    assert to_money(7) == Decimal("7.00")


def test_to_money_float_uses_decimal_text_so_0_1_stays_exact():
    assert to_money(0.1) + to_money(0.2) == Decimal("0.30")


@pytest.mark.parametrize("bad", [True, None, "abc", float("nan"), float("inf"), [1]])
def test_to_money_rejects_non_amounts(bad):
    with pytest.raises(ValueError):
        to_money(bad)


def test_line_total_is_quantity_times_price_minus_discount():
    assert line_total(Decimal("2"), Decimal("349.99"), Decimal("50")) == Decimal("649.98")


def test_line_total_refuses_zero_quantity_and_oversized_discount():
    with pytest.raises(ValueError):
        line_total(0, "10")
    with pytest.raises(ValueError):
        line_total(1, "10", "10.01")


def test_sale_totals_sums_lines():
    totals = sale_totals([
        (Decimal("2"), "100.00", "10.00"),   # 200 - 10 = 190
        (Decimal("1"), "49.99", "0"),        # 49.99
    ])
    assert totals.subtotal == Decimal("249.99")
    assert totals.discount_total == Decimal("10.00")
    assert totals.total_amount == Decimal("239.99")


def test_payment_status_is_derived_from_total_and_received():
    assert payment_status("500", "0") == "unpaid"
    assert payment_status("500", "120.50") == "partial"
    assert payment_status("500", "500") == "paid"
    assert payment_status("500", "600") == "paid"
    assert payment_status("0", "0") == "paid"


def test_balance_due_never_negative():
    assert balance_due("500", "120.50") == Decimal("379.50")
    assert balance_due("500", "600") == Decimal("0.00")


# ── role scope ───────────────────────────────────────────────────────────────

def _emp(role, employee_id=7, branch_id=3):
    return SimpleNamespace(id=employee_id, branch_id=branch_id, _role_slug=role)


def _sale(branch_id=3, created_by=7):
    return SimpleNamespace(branch_id=branch_id, created_by=created_by)


@pytest.mark.parametrize("role", ["admin", "manager"])
def test_heads_have_no_scope_limit_in_any_branch(role):
    head = _emp(role, branch_id=3)
    assert scope_clauses(head) == []
    assert can_view_sale(head, _sale(branch_id=99, created_by=1)) is True


def test_staff_sees_only_own_branch_and_own_sales():
    staff = _emp("sales_executive")
    assert can_view_sale(staff, _sale(branch_id=3, created_by=7)) is True
    assert can_view_sale(staff, _sale(branch_id=3, created_by=8)) is False  # other person, same branch
    assert can_view_sale(staff, _sale(branch_id=4, created_by=7)) is False  # own sale, other branch


def test_staff_without_branch_sees_nothing():
    staff = _emp("sales_executive", branch_id=None)
    clauses = scope_clauses(staff)
    assert len(clauses) == 1
    assert can_view_sale(staff, _sale()) is False


def test_staff_outside_scope_gets_404_not_403():
    staff = _emp("sales_executive")
    with pytest.raises(HTTPException) as exc:
        ensure_can_view_sale(staff, _sale(created_by=8))
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        ensure_can_edit_sale(staff, _sale(created_by=8))
    assert exc.value.status_code == 404


def test_scope_adds_where_clauses_for_staff_only():
    from sqlalchemy import select as sa_select

    base = sa_select(Sale)
    assert "WHERE" in str(apply_sales_scope(base, _emp("sales_executive")).compile())
    assert "WHERE" not in str(apply_sales_scope(base, _emp("admin")).compile())


# ── models (SQLite, sales tables only) ───────────────────────────────────────

@pytest.fixture()
def session():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _no_fk(dbapi_conn, _):
        dbapi_conn.execute("PRAGMA foreign_keys=OFF")

    tables = [Sale.__table__, SaleItem.__table__, SalePayment.__table__, SaleSequence.__table__]
    Base.metadata.create_all(engine, tables=tables)
    with Session(engine) as db:
        yield db
    engine.dispose()


def _new_sale(**overrides):
    values = dict(
        sale_no="M-2026-0001",
        contact_id=1,
        branch_id=1,
        source="direct",
        order_status="placed",
        subtotal=Decimal("200.00"),
        discount_total=Decimal("10.00"),
        total_amount=Decimal("190.00"),
        created_by=1,
    )
    values.update(overrides)
    return Sale(**values)


def test_sale_with_items_and_payments_round_trips(session):
    sale = _new_sale()
    sale.items.append(SaleItem(product_name="300L tank", quantity=Decimal("2"),
                               unit_price=Decimal("100.00"), discount=Decimal("10.00"),
                               line_total=Decimal("190.00")))
    sale.payments.append(SalePayment(amount=Decimal("90.00"), method="cash", recorded_by=1))
    session.add(sale)
    session.commit()

    loaded = session.scalar(select(Sale).where(Sale.sale_no == "M-2026-0001"))
    assert [i.product_name for i in loaded.items] == ["300L tank"]
    assert sum(p.amount for p in loaded.payments) == Decimal("90.00")


def test_deleting_a_sale_removes_its_items_and_payments(session):
    sale = _new_sale()
    sale.items.append(SaleItem(product_name="x", quantity=Decimal("1"), unit_price=Decimal("1"),
                               line_total=Decimal("1")))
    sale.payments.append(SalePayment(amount=Decimal("1"), method="upi", recorded_by=1))
    session.add(sale)
    session.commit()

    session.delete(sale)
    session.commit()
    assert session.scalar(select(SaleItem)) is None
    assert session.scalar(select(SalePayment)) is None


def test_cancelled_sale_needs_a_reason(session):
    session.add(_new_sale(order_status="cancelled", cancel_reason=None))
    with pytest.raises(IntegrityError):
        session.commit()


def test_payment_method_other_needs_a_note(session):
    sale = _new_sale()
    session.add(sale)
    session.commit()
    session.add(SalePayment(sale_id=sale.id, amount=Decimal("5"), method="other", recorded_by=1))
    with pytest.raises(IntegrityError):
        session.commit()


def test_payment_amount_must_be_positive(session):
    sale = _new_sale()
    session.add(sale)
    session.commit()
    session.add(SalePayment(sale_id=sale.id, amount=Decimal("0"), method="cash", recorded_by=1))
    with pytest.raises(IntegrityError):
        session.commit()
