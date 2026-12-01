"""
Product routes — the tenant's product catalogue (Phase 6).

ROUTE OVERVIEW:
    GET   /products              — search and page products (any employee)
    GET   /products/{id}         — one product, with its full data bag (any employee)
    POST  /products              — add a product (admin and manager only)
    PATCH /products/{id}         — change a product (admin and manager only)

RULES:
    - There is no hard delete. To retire a product, PATCH it with is_active=false.
      Inactive products stay on existing contact lines and can no longer be attached.
    - Prices and product data are checked by services/product_service.py.
    - Staff may read the catalogue so they can quote and attach products. Only heads write it.

LIST FIELDS:
    Each row in GET /products carries `list_fields`: one entry per ACTIVE product field
    definition that has show_in_list=true, with this product's value for that field.
"""

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from auth import get_current_user, get_tenant_db, require_roles
from models import Employee
from models.product import Product
from schemas.product import (
    ProductCreate,
    ProductListItem,
    ProductListField,
    ProductListResponse,
    ProductResponse,
    ProductUpdate,
)
from services.product_service import (
    ensure_valid_product,
    load_field_definitions,
    validate_prices,
    validate_product_data,
)

router = APIRouter(
    prefix="/products",
    tags=["products"],
    dependencies=[Depends(get_current_user)],
)

HEAD_ONLY = Depends(require_roles("admin", "manager"))


def _get_product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return product


def _list_item(product: Product, show_defs) -> ProductListItem:
    data = product.data or {}
    return ProductListItem(
        id=product.id,
        name=product.name,
        price=product.price,
        offer_price=product.offer_price,
        sku=product.sku,
        is_active=product.is_active,
        list_fields=[
            ProductListField(
                field_name=d.field_name,
                field_label=d.field_label,
                field_type=d.field_type,
                value=data.get(d.field_name),
            )
            for d in show_defs
        ],
    )


@router.get("", response_model=ProductListResponse, summary="Search and page products")
def list_products(
    q: str | None = Query(None, max_length=120, description="Matches part of the name or the SKU"),
    active: bool | None = Query(None, description="true = active only, false = inactive only, omit = all"),
    sort: Literal["name", "price_asc", "price_desc", "updated_desc"] = Query(
        "name", description="name = A–Z, price_asc / price_desc = by price, updated_desc = recently updated first"
    ),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_tenant_db),
):
    conditions = []
    if active is not None:
        conditions.append(Product.is_active.is_(active))
    term = (q or "").strip()
    if term:
        conditions.append(
            or_(
                Product.name.icontains(term, autoescape=True),
                Product.sku.icontains(term, autoescape=True),
            )
        )

    order_by = {
        "name": (Product.name, Product.id),
        "price_asc": (Product.price, Product.id),
        "price_desc": (Product.price.desc(), Product.id),
        "updated_desc": (Product.updated_at.desc().nulls_last(), Product.id.desc()),
    }[sort]

    total = db.scalar(select(func.count(Product.id)).where(*conditions)) or 0
    rows = db.scalars(
        select(Product)
        .where(*conditions)
        .order_by(*order_by)
        .offset(skip)
        .limit(limit)
    ).all()

    show_defs = [d for d in load_field_definitions(db) if d.show_in_list]
    return ProductListResponse(
        items=[_list_item(p, show_defs) for p in rows],
        total=total,
        skip=skip,
        limit=limit,
    )


@router.get("/{product_id}", response_model=ProductResponse, summary="Get one product")
def get_product(product_id: int, db: Session = Depends(get_tenant_db)):
    return _get_product(db, product_id)


@router.post(
    "",
    response_model=ProductResponse,
    status_code=201,
    summary="Add a product (admin and manager only)",
    dependencies=[HEAD_ONLY],
)
def create_product(
    body: ProductCreate,
    db: Session = Depends(get_tenant_db),
    actor: Employee = Depends(get_current_user),
):
    ensure_valid_product(db, body.price, body.offer_price, body.data)
    product = Product(
        name=body.name,
        price=body.price,
        offer_price=body.offer_price,
        sku=body.sku,
        description=body.description,
        is_active=body.is_active,
        data=body.data,
        created_by=actor.id,
    )
    db.add(product)
    db.commit()
    db.refresh(product)
    return product


@router.patch(
    "/{product_id}",
    response_model=ProductResponse,
    summary="Change a product (admin and manager only)",
    dependencies=[HEAD_ONLY],
)
def update_product(
    product_id: int,
    body: ProductUpdate,
    db: Session = Depends(get_tenant_db),
    actor: Employee = Depends(get_current_user),
):
    """
    Only the fields sent are changed. To deactivate, send {"is_active": false}.

    `data`, when sent, replaces the whole data bag (it is not merged key by key).
    Sending null for name, price, is_active or data is refused, because those cannot be empty.
    Sending null for offer_price clears the offer.
    """
    product = _get_product(db, product_id)
    changes = body.model_dump(exclude_unset=True)

    for key in ("name", "price", "is_active"):
        if key in changes and changes[key] is None:
            raise HTTPException(status_code=422, detail=f"{key.replace('_', ' ').capitalize()} cannot be empty.")
    if "data" in changes and changes["data"] is None:
        raise HTTPException(status_code=422, detail="Product data must be an object.")

    if "price" in changes or "offer_price" in changes:
        validate_prices(
            changes.get("price", product.price),
            changes.get("offer_price", product.offer_price),
        )
    if "data" in changes:
        validate_product_data(load_field_definitions(db), changes["data"])

    for key, value in changes.items():
        setattr(product, key, value)
    product.updated_at = datetime.now(timezone.utc)
    product.updated_by = actor.id
    db.add(product)
    db.commit()
    db.refresh(product)
    return product
