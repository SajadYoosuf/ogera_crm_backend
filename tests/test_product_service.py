"""
Unit tests for services/product_service.py (Phase 5 rules).

These test the pure rule functions only. No database, no app client.
"""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from services.product_service import (
    effective_unit_price,
    validate_field_definition_shape,
    validate_prices,
    validate_product_data,
    validate_quantity,
)


def _defn(name, ftype, *, label=None, options=None, required=False, active=True):
    return SimpleNamespace(
        field_name=name,
        field_label=label or name,
        field_type=ftype,
        options=options,
        is_required=required,
        is_active=active,
    )


def _status(exc: HTTPException) -> int:
    return exc.status_code


# ── Rule 1: offer price ───────────────────────────────────────────────────────

def test_offer_price_equal_to_price_is_allowed():
    validate_prices(Decimal("100.00"), Decimal("100.00"))


def test_offer_price_below_price_is_allowed():
    validate_prices(Decimal("100.00"), Decimal("79.50"))


def test_offer_price_above_price_is_refused():
    with pytest.raises(HTTPException) as exc:
        validate_prices(Decimal("100.00"), Decimal("100.01"))
    assert _status(exc.value) == 422
    assert "cannot be higher" in exc.value.detail


def test_no_offer_price_is_allowed():
    validate_prices(Decimal("250.00"), None)


def test_negative_price_is_refused():
    with pytest.raises(HTTPException):
        validate_prices(Decimal("-1"), None)


def test_negative_offer_price_is_refused():
    with pytest.raises(HTTPException):
        validate_prices(Decimal("10"), Decimal("-0.01"))


# ── Rule 2: quantity ──────────────────────────────────────────────────────────

def test_positive_quantity_is_allowed():
    validate_quantity(Decimal("0.5"))
    validate_quantity(Decimal("3"))


@pytest.mark.parametrize("qty", [Decimal("0"), Decimal("-1")])
def test_zero_or_negative_quantity_is_refused(qty):
    with pytest.raises(HTTPException) as exc:
        validate_quantity(qty)
    assert _status(exc.value) == 422


# ── Rule 4: unit price snapshot ───────────────────────────────────────────────

def test_snapshot_uses_offer_price_when_set():
    assert effective_unit_price(Decimal("100"), Decimal("80")) == Decimal("80")


def test_snapshot_uses_list_price_when_no_offer():
    assert effective_unit_price(Decimal("100"), None) == Decimal("100")


# ── Field definition shape ────────────────────────────────────────────────────

def test_dropdown_needs_options_and_strips_blanks():
    assert validate_field_definition_shape("dropdown", [" plastic ", "", "steel"]) == ["plastic", "steel"]


def test_dropdown_without_options_is_refused():
    with pytest.raises(HTTPException):
        validate_field_definition_shape("dropdown", [])


def test_non_dropdown_with_options_is_refused():
    with pytest.raises(HTTPException):
        validate_field_definition_shape("number", ["a"])


def test_non_dropdown_returns_no_options():
    assert validate_field_definition_shape("text", None) is None


def test_unknown_field_type_is_refused():
    with pytest.raises(HTTPException):
        validate_field_definition_shape("date", None)


# ── Rule 3: product data against definitions ──────────────────────────────────

def test_data_with_no_definitions_is_allowed():
    validate_product_data([], {"anything": 1})


def test_required_field_missing_is_refused():
    defs = [_defn("capacity", "number", label="Capacity", required=True)]
    with pytest.raises(HTTPException) as exc:
        validate_product_data(defs, {})
    assert exc.value.detail == "Capacity is required."


def test_required_field_blank_string_is_refused():
    defs = [_defn("material", "text", required=True)]
    with pytest.raises(HTTPException):
        validate_product_data(defs, {"material": "   "})


def test_optional_field_missing_is_allowed():
    defs = [_defn("material", "text")]
    validate_product_data(defs, {})


def test_dropdown_value_in_options_is_allowed():
    defs = [_defn("material", "dropdown", options=["plastic", "steel"])]
    validate_product_data(defs, {"material": "steel"})


def test_dropdown_value_not_in_options_is_refused():
    defs = [_defn("material", "dropdown", label="Material", options=["plastic", "steel"])]
    with pytest.raises(HTTPException) as exc:
        validate_product_data(defs, {"material": "glass"})
    assert exc.value.detail == "Material must be one of the listed options."


def test_number_accepts_int_float_and_decimal():
    defs = [_defn("capacity", "number")]
    for value in (5, 5.5, Decimal("5.50")):
        validate_product_data(defs, {"capacity": value})


def test_number_refuses_text_and_bool():
    defs = [_defn("capacity", "number", label="Capacity")]
    for value in ("5", True):
        with pytest.raises(HTTPException) as exc:
            validate_product_data(defs, {"capacity": value})
        assert exc.value.detail == "Capacity must be a number."


def test_boolean_accepts_only_bool():
    defs = [_defn("certified", "boolean")]
    validate_product_data(defs, {"certified": False})
    with pytest.raises(HTTPException):
        validate_product_data(defs, {"certified": "yes"})


def test_text_refuses_non_string():
    defs = [_defn("note", "text", label="Note")]
    with pytest.raises(HTTPException) as exc:
        validate_product_data(defs, {"note": 12})
    assert exc.value.detail == "Note must be text."


def test_inactive_definition_is_not_checked():
    defs = [_defn("old", "number", required=True, active=False)]
    validate_product_data(defs, {})


def test_unknown_keys_are_allowed_like_contact_profiles():
    defs = [_defn("material", "text")]
    validate_product_data(defs, {"material": "steel", "legacy_key": 1})
