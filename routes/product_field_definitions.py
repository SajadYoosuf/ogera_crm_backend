"""
Product field definition routes — admin-editable extra fields for product data (Phase 6).

Mirrors routes/contact_fields.py. A definition says which key lives in products.data, its
label, its type (text, dropdown, number, boolean), its dropdown options, and whether it is
required or shown in the product list.

ROUTE OVERVIEW:
    GET   /product-field-definitions                — active definitions (any employee)
    GET   /product-field-definitions/all            — including inactive (admin and manager)
    POST  /product-field-definitions                — add a field (admin and manager)
    PATCH /product-field-definitions/by-id/{id}     — change a field (admin and manager)

field_name and field_type are fixed once created. Only the label, options, flags, order and
active state can change.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from auth import get_current_user, get_tenant_db, require_roles
from models import Employee
from models.product_field_definition import ProductFieldDefinition
from schemas.product_field_definition import (
    ProductFieldDefinitionCreate,
    ProductFieldDefinitionResponse,
    ProductFieldDefinitionUpdate,
)
from services.product_service import validate_field_definition_shape

router = APIRouter(
    prefix="/product-field-definitions",
    tags=["product-fields"],
    dependencies=[Depends(get_current_user)],
)

HEAD_ONLY = Depends(require_roles("admin", "manager"))


@router.get(
    "",
    response_model=list[ProductFieldDefinitionResponse],
    summary="List active product field definitions",
)
def list_product_field_definitions(db: Session = Depends(get_tenant_db)):
    return list(
        db.scalars(
            select(ProductFieldDefinition)
            .where(ProductFieldDefinition.is_active.is_(True))
            .order_by(ProductFieldDefinition.sort_order, ProductFieldDefinition.id)
        ).all()
    )


# /all is declared as its own path, so it never collides with an id.
@router.get(
    "/all",
    response_model=list[ProductFieldDefinitionResponse],
    summary="List all product field definitions including inactive (admin and manager)",
    dependencies=[HEAD_ONLY],
)
def list_all_product_field_definitions(db: Session = Depends(get_tenant_db)):
    return list(
        db.scalars(
            select(ProductFieldDefinition).order_by(ProductFieldDefinition.sort_order, ProductFieldDefinition.id)
        ).all()
    )


@router.post(
    "",
    response_model=ProductFieldDefinitionResponse,
    status_code=201,
    summary="Add a product field definition (admin and manager)",
    dependencies=[HEAD_ONLY],
)
def create_product_field_definition(
    body: ProductFieldDefinitionCreate,
    db: Session = Depends(get_tenant_db),
    _: Employee = Depends(get_current_user),
):
    """
    Rules:
      - field_name must be unique across all product fields (it is the key in products.data).
      - A dropdown needs at least one option. Other types must not have options.
      - sort_order is max+1 when omitted.

    RAISES: 409 if field_name is already used, 422 for a bad type or options.
    """
    options = validate_field_definition_shape(body.field_type, body.options)

    taken = db.scalar(
        select(ProductFieldDefinition.id).where(ProductFieldDefinition.field_name == body.field_name)
    )
    if taken is not None:
        raise HTTPException(
            status_code=409,
            detail=f"A product field named '{body.field_name}' already exists",
        )

    sort_order = body.sort_order
    if sort_order is None:
        sort_order = (db.scalar(select(func.max(ProductFieldDefinition.sort_order))) or 0) + 1

    defn = ProductFieldDefinition(
        field_name=body.field_name,
        field_label=body.field_label,
        field_type=body.field_type,
        options=options,
        is_required=body.is_required,
        sort_order=sort_order,
        show_in_list=body.show_in_list,
        is_active=True,
    )
    db.add(defn)
    db.commit()
    db.refresh(defn)
    return defn


@router.patch(
    "/by-id/{definition_id}",
    response_model=ProductFieldDefinitionResponse,
    summary="Change a product field definition (admin and manager)",
    dependencies=[HEAD_ONLY],
)
def update_product_field_definition(
    definition_id: int,
    body: ProductFieldDefinitionUpdate,
    db: Session = Depends(get_tenant_db),
    _: Employee = Depends(get_current_user),
):
    """Only the fields sent are changed. RAISES: 404 if the definition does not exist, 422 for bad options."""
    defn = db.get(ProductFieldDefinition, definition_id)
    if defn is None:
        raise HTTPException(status_code=404, detail="Field definition not found")

    changes = body.model_dump(exclude_unset=True)
    for key in ("field_label", "is_required", "sort_order", "show_in_list", "is_active"):
        if key in changes and changes[key] is None:
            raise HTTPException(status_code=422, detail=f"{key.replace('_', ' ').capitalize()} cannot be empty.")

    if "options" in changes:
        changes["options"] = validate_field_definition_shape(defn.field_type, changes["options"])

    for key, value in changes.items():
        setattr(defn, key, value)
    db.add(defn)
    db.commit()
    db.refresh(defn)
    return defn
