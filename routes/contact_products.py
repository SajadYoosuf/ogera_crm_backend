"""
Contact product routes — products attached to a contact (Phase 6).

ROUTE OVERVIEW:
    GET    /contacts/{id}/products                  — the contact's product lines (any employee)
    POST   /contacts/{id}/products                  — attach a product (201), or update an existing line (200)
    PATCH  /contacts/{id}/products/{product_id}     — change quantity or notes
    DELETE /contacts/{id}/products/{product_id}     — detach (204), logged in record_logs

ACCESS (services/lead_access.py):
    - Reading follows contact visibility: every signed-in employee can open every contact.
    - Writing follows the same rule as logging on a contact (ensure_can_log_on_contact):
      admin and manager, the contact's assignee or creator, or an employee with an open task on it.

PRICE SNAPSHOT:
    unit_price_snapshot is set once, when the product is first attached. It is the effective
    price then (the offer price if set, otherwise the list price). Later price changes do not
    rewrite it, and re-attaching an existing product keeps the original snapshot.
"""


from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from auth import get_current_user, get_tenant_db
from contact_lookup import get_live_contact
from models import Employee
from models.contact_product import ContactProduct
from models.product import Product
from schemas.product import (
    ContactProductCreate,
    ContactProductLineResponse,
    ContactProductUpdate,
)
from services.lead_access import ensure_can_log_on_contact
from services.product_service import effective_unit_price, validate_quantity
from schemas.sale import SalePrefillItem, SalePrefillResponse
from services.record_log_service import add_log
from services.sale_pending_service import has_won_log

router = APIRouter(
    prefix="/contacts",
    tags=["contact-products"],
    dependencies=[Depends(get_current_user)],
)


def _line(row: ContactProduct, product: Product) -> ContactProductLineResponse:
    return ContactProductLineResponse(
        id=row.id,
        contact_id=row.contact_id,
        product_id=row.product_id,
        quantity=row.quantity,
        notes=row.notes,
        unit_price_snapshot=row.unit_price_snapshot,
        added_by=row.added_by,
        added_at=row.added_at,
        product_name=product.name,
        product_sku=product.sku,
        product_is_active=product.is_active,
    )


def _get_line(db: Session, contact_id: int, product_id: int) -> tuple[ContactProduct, Product]:
    pair = db.execute(
        select(ContactProduct, Product)
        .join(Product, Product.id == ContactProduct.product_id)
        .where(ContactProduct.contact_id == contact_id, ContactProduct.product_id == product_id)
    ).first()
    if pair is None:
        raise HTTPException(status_code=404, detail="This product is not attached to the contact")
    return pair[0], pair[1]


@router.get(
    "/{contact_id}/products",
    response_model=list[ContactProductLineResponse],
    summary="List a contact's products",
)
def list_contact_products(contact_id: int, db: Session = Depends(get_tenant_db)):
    get_live_contact(db, contact_id)
    rows = db.execute(
        select(ContactProduct, Product)
        .join(Product, Product.id == ContactProduct.product_id)
        .where(ContactProduct.contact_id == contact_id)
        .order_by(ContactProduct.added_at, ContactProduct.id)
    ).all()
    return [_line(row, product) for row, product in rows]


@router.post(
    "/{contact_id}/products",
    response_model=ContactProductLineResponse,
    status_code=201,
    summary="Attach a product to a contact",
    responses={200: {"description": "The product was already attached; its quantity and notes were updated"}},
)
def attach_product(
    contact_id: int,
    body: ContactProductCreate,
    response: Response,
    db: Session = Depends(get_tenant_db),
    actor: Employee = Depends(get_current_user),
):
    """
    Attach a product. If it is already attached, update its quantity and notes instead
    (one row per contact and product; the response is 200 in that case, 201 for a new line).

    RAISES: 404 if the contact or product does not exist, 403 if the employee may not work on
    this contact, 422 if the product is inactive.
    """
    contact = get_live_contact(db, contact_id)
    ensure_can_log_on_contact(actor, contact)
    validate_quantity(body.quantity)

    product = db.get(Product, body.product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    row = db.scalar(
        select(ContactProduct).where(
            ContactProduct.contact_id == contact_id,
            ContactProduct.product_id == body.product_id,
        )
    )
    if row is not None:
        row.quantity = body.quantity
        row.notes = body.notes
        db.add(row)
        db.commit()
        db.refresh(row)
        response.status_code = 200
        return _line(row, product)

    if not product.is_active:
        raise HTTPException(status_code=422, detail="This product is inactive and cannot be added.")

    row = ContactProduct(
        contact_id=contact_id,
        product_id=body.product_id,
        quantity=body.quantity,
        notes=body.notes,
        unit_price_snapshot=effective_unit_price(product.price, product.offer_price),
        added_by=actor.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _line(row, product)


@router.patch(
    "/{contact_id}/products/{product_id}",
    response_model=ContactProductLineResponse,
    summary="Change a product line's quantity or notes",
)
def update_contact_product(
    contact_id: int,
    product_id: int,
    body: ContactProductUpdate,
    db: Session = Depends(get_tenant_db),
    actor: Employee = Depends(get_current_user),
):
    """Only the fields sent are changed. Quantity cannot be null or zero. Notes can be cleared with null."""
    contact = get_live_contact(db, contact_id)
    ensure_can_log_on_contact(actor, contact)

    row, product = _get_line(db, contact_id, product_id)
    changes = body.model_dump(exclude_unset=True)
    if "quantity" in changes:
        if changes["quantity"] is None:
            raise HTTPException(status_code=422, detail="Quantity cannot be empty.")
        validate_quantity(changes["quantity"])

    for key, value in changes.items():
        setattr(row, key, value)
    db.add(row)
    db.commit()
    db.refresh(row)
    return _line(row, product)


@router.delete(
    "/{contact_id}/products/{product_id}",
    status_code=204,
    summary="Detach a product from a contact",
    response_class=Response,
)
def detach_product(
    contact_id: int,
    product_id: int,
    db: Session = Depends(get_tenant_db),
    actor: Employee = Depends(get_current_user),
):
    contact = get_live_contact(db, contact_id)
    ensure_can_log_on_contact(actor, contact)

    row, product = _get_line(db, contact_id, product_id)
    add_log(
        db,
        entity_type="contact",
        entity_id=contact_id,
        action="product_detached",
        actor_id=actor.id,
        old_value=f"{product.name} x {row.quantity}",
    )
    db.delete(row)
    db.commit()
    return Response(status_code=204)


@router.get(
    "/{contact_id}/sale-prefill",
    response_model=SalePrefillResponse,
    summary="Items to prefill a new sale from this contact's products",
)
def get_sale_prefill(contact_id: int, db: Session = Depends(get_tenant_db)):
    """
    BE-24. The contact's product lines with current list and offer prices. Creates nothing.
    Reading follows contact visibility, like the product list above.
    """
    contact = get_live_contact(db, contact_id)
    pairs = db.execute(
        select(ContactProduct, Product)
        .join(Product, Product.id == ContactProduct.product_id)
        .where(ContactProduct.contact_id == contact_id)
        .order_by(ContactProduct.added_at, ContactProduct.id)
    ).all()
    items = [
        SalePrefillItem(
            product_id=product.id,
            product_name=product.name,
            product_is_active=product.is_active,
            quantity=row.quantity,
            notes=row.notes,
            list_price=product.price,
            offer_price=product.offer_price,
            unit_price=effective_unit_price(product.price, product.offer_price),
        )
        for row, product in pairs
    ]
    return SalePrefillResponse(
        contact_id=contact.id,
        name=contact.name,
        phone=contact.phone,
        items=items,
        has_won=has_won_log(db, contact.id),
    )
