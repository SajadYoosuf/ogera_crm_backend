"""
Schemas for products and contact-product lines (Phase 5).

Money fields are Decimal with max 12 digits and 2 decimal places, matching Numeric(12, 2).
The business rules (offer_price <= price, quantity > 0, data checked against field
definitions) are in services/product_service.py, not here.
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]


class ProductCreate(BaseModel):
    """Body for POST /products."""
    name: Annotated[str, Field(min_length=1, max_length=120)]
    price: Money
    offer_price: Money | None = None
    sku: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    description: str | None = None
    is_active: bool = True
    data: dict = Field(default_factory=dict)


class ProductUpdate(BaseModel):
    """Body for PATCH /products/{id}. Only the fields sent are changed."""
    name: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    price: Money | None = None
    offer_price: Money | None = None
    sku: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    description: str | None = None
    is_active: bool | None = None
    data: dict | None = None


class ProductResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    price: Decimal
    offer_price: Decimal | None
    sku: str | None
    description: str | None
    is_active: bool
    data: dict
    created_by: int | None
    created_at: datetime | None
    updated_at: datetime | None
    updated_by: int | None


class ContactProductCreate(BaseModel):
    """Body for POST /contacts/{id}/products."""
    product_id: int
    quantity: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)] = Decimal("1")
    notes: str | None = None


class ContactProductResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    contact_id: int
    product_id: int
    quantity: Decimal
    notes: str | None
    unit_price_snapshot: Decimal
    added_by: int | None
    added_at: datetime | None


class ProductListField(BaseModel):
    """One product field that the admin marked show_in_list, with this product's value."""
    field_name: str
    field_label: str
    field_type: str
    value: Any = None


class ProductListItem(BaseModel):
    """One row in GET /products. Lighter than ProductResponse: no description, no full data bag."""
    id: int
    name: str
    price: Decimal
    offer_price: Decimal | None
    sku: str | None
    is_active: bool
    list_fields: list[ProductListField]


class ProductListResponse(BaseModel):
    items: list[ProductListItem]
    total: int
    skip: int
    limit: int


class ContactProductUpdate(BaseModel):
    """Body for PATCH /contacts/{id}/products/{product_id}. Only the fields sent are changed."""
    quantity: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)] | None = None
    notes: str | None = None


class ContactProductLineResponse(ContactProductResponse):
    """A contact's product line, with the product's name and SKU so the UI needs no second call."""
    product_name: str
    product_sku: str | None
    product_is_active: bool
