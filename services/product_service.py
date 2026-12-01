"""
Product service — business rules for products and contact-product lines (Phase 5).

RULES
    1. offer_price, when set, must be <= price.
    2. quantity must be > 0.
    3. product data values are checked against the active product_field_definitions:
         - required fields must have a value,
         - dropdown values must be one of the options,
         - number values must be numbers (not booleans or text),
         - boolean values must be true/false,
         - text values must be strings.
       Keys with no definition are allowed, the same as contact profile data, so an admin
       can add a field later without breaking old records.
    4. A contact-product line's unit_price_snapshot is the effective price at the time it
       is added: offer_price if set, otherwise price.

Errors are raised as HTTPException(422) with one plain sentence in `detail`, matching the
other services (contact_field_service).

The rule functions are pure (no database), so they can be tested directly. Only
load_field_definitions() touches the session.
"""

from decimal import Decimal
from typing import Any, Iterable

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from models.product_field_definition import ProductFieldDefinition

FIELD_TYPES = ("text", "dropdown", "number", "boolean")


def _unprocessable(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=message)


def validate_prices(price: Decimal, offer_price: Decimal | None) -> None:
    """Rule 1: offer_price, when set, must be <= price (and both must be >= 0)."""
    if price is None or price < 0:
        raise _unprocessable("Price must be zero or more.")
    if offer_price is not None:
        if offer_price < 0:
            raise _unprocessable("Offer price must be zero or more.")
        if offer_price > price:
            raise _unprocessable("Offer price cannot be higher than the price.")


def validate_quantity(quantity: Decimal) -> None:
    """Rule 2: quantity must be greater than zero."""
    if quantity is None or quantity <= 0:
        raise _unprocessable("Quantity must be greater than zero.")


def effective_unit_price(price: Decimal, offer_price: Decimal | None) -> Decimal:
    """Rule 4: the price a contact is quoted — the offer price if there is one, else the list price."""
    return offer_price if offer_price is not None else price


def validate_field_definition_shape(field_type: str, options: list[str] | None) -> list[str] | None:
    """Dropdowns need options; the other types must not have any. Returns the options to store."""
    if field_type not in FIELD_TYPES:
        raise _unprocessable("Field type must be text, dropdown, number or boolean.")
    if field_type == "dropdown":
        cleaned = [o.strip() for o in (options or []) if o and o.strip()]
        if not cleaned:
            raise _unprocessable("A dropdown field needs at least one option.")
        return cleaned
    if options:
        raise _unprocessable("Only dropdown fields can have options.")
    return None


def _is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _type_error(definition: ProductFieldDefinition, value: Any) -> str | None:
    """Return a message if the value does not fit the field type, else None."""
    ftype = definition.field_type
    label = definition.field_label or definition.field_name
    if ftype == "dropdown":
        if not isinstance(value, str) or value not in (definition.options or []):
            return f"{label} must be one of the listed options."
    elif ftype == "number":
        # bool is a subclass of int in Python, so exclude it explicitly.
        if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
            return f"{label} must be a number."
    elif ftype == "boolean":
        if not isinstance(value, bool):
            return f"{label} must be true or false."
    elif ftype == "text":
        if not isinstance(value, str):
            return f"{label} must be text."
    return None


def validate_product_data(definitions: Iterable[ProductFieldDefinition], data: dict | None) -> None:
    """Rule 3: check product data against the given definitions (pure, no database)."""
    values = data or {}
    for definition in definitions:
        if not definition.is_active:
            continue
        value = values.get(definition.field_name)
        if _is_missing(value):
            if definition.is_required:
                label = definition.field_label or definition.field_name
                raise _unprocessable(f"{label} is required.")
            continue
        problem = _type_error(definition, value)
        if problem:
            raise _unprocessable(problem)


def load_field_definitions(db: Session) -> list[ProductFieldDefinition]:
    """Active product field definitions for this tenant, in display order."""
    return list(
        db.scalars(
            select(ProductFieldDefinition)
            .where(ProductFieldDefinition.is_active.is_(True))
            .order_by(ProductFieldDefinition.sort_order, ProductFieldDefinition.id)
        ).all()
    )


def ensure_valid_product(
    db: Session,
    price: Decimal,
    offer_price: Decimal | None,
    data: dict | None,
) -> None:
    """Run rules 1 and 3 together. Use on create, and on update with the merged values."""
    validate_prices(price, offer_price)
    validate_product_data(load_field_definitions(db), data)
