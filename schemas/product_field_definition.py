"""
Schemas for product_field_definitions — admin-editable metadata for product data keys.

The field_name is the key stored in products.data (e.g. "capacity_litres").
Type rules (dropdown needs options, others must not have them) are checked in
services/product_service.py.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

ProductFieldType = Literal["text", "dropdown", "number", "boolean"]


class ProductFieldDefinitionCreate(BaseModel):
    """Body for POST /product-field-definitions (admin only)."""
    field_name: Annotated[str, Field(min_length=1, max_length=50, pattern=r"^[a-z_][a-z0-9_]*$")]
    field_label: Annotated[str, Field(min_length=1, max_length=100)]
    field_type: ProductFieldType
    options: list[Annotated[str, Field(min_length=1, max_length=80)]] | None = None
    is_required: bool = False
    sort_order: int | None = None           # auto-assigned (max+1) when omitted
    show_in_list: bool = False


class ProductFieldDefinitionUpdate(BaseModel):
    """Admin can change the label, options, required flag, order, list flag and active status.
    field_name and field_type are fixed once created."""
    field_label: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    options: list[Annotated[str, Field(min_length=1, max_length=80)]] | None = None
    is_required: bool | None = None
    sort_order: int | None = None
    show_in_list: bool | None = None
    is_active: bool | None = None


class ProductFieldDefinitionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    field_name: str
    field_label: str
    field_type: str
    options: list[str] | None
    is_required: bool
    sort_order: int
    show_in_list: bool
    is_active: bool
