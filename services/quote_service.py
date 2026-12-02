"""
Business logic for consumer quotations.

Spec: docs/quotations-consumer-spec.md §5 and §9.

One transaction per mutation. All stage moves go through _move_contact_stage(),
which mirrors the logic in routes/contacts.py set_contact_stage() but runs
inside the quote transaction (no second HTTP call needed).

ENTRY POINTS (called by routes/quotations.py):
    create_quote(db, employee, body)        → Quotation
    update_quote(db, employee, quote, body) → Quotation
    send_quote(db, employee, quote)         → Quotation
    accept_quote(db, employee, quote)       → Quotation
    reject_quote(db, employee, quote, reason) → Quotation
    delete_quote(db, employee, quote)       → Quotation  (soft delete, draft only)
    convert_to_sale(db, employee, quote)    → Quotation  (creates Sale row, sets sale_id)
    list_quotes(db, employee, **filters)    → (list[row_dict], total)
    get_quote(db, quote_id)                 → Quotation | None
"""

import datetime
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from models.contact import Contact
from models.employee import Employee
from models.lead_stage import LeadStage
from models.pipeline_stage import PipelineStage
from models.quotation import Quotation
from models.quotation_item import QuotationItem
from models.sale import Sale
from models.sale_item import SaleItem
from services.money import ZERO, line_total, sale_totals, to_money
from services.quote_number import next_quote_no
from services.record_log_service import add_log

UTC = datetime.timezone.utc
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


# ── Internal helpers ─────────────────────────────────────────────────────────

def _now_utc() -> datetime.datetime:
    return datetime.datetime.now(UTC)


def _effective_status(quote: Quotation) -> str:
    """Return 'expired' when the quote is sent but past its valid_until date."""
    if quote.status == "sent" and quote.valid_until is not None:
        today = datetime.datetime.now(IST).date()
        if quote.valid_until < today:
            return "expired"
    return quote.status


def _build_items(items_in) -> list[dict]:
    """Validate and compute line_total for each item. Returns list of dicts."""
    prepared = []
    for idx, item in enumerate(items_in, start=1):
        name = (item.product_name or "").strip()
        if not name:
            raise HTTPException(status_code=422, detail=f"Line {idx}: product name is required.")
        try:
            lt = line_total(item.quantity, item.unit_price, item.discount)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Line {idx}: {exc}.") from exc
        prepared.append({
            "product_id": item.product_id,
            "product_name": name[:120],
            "quantity": to_money(item.quantity),
            "unit_price": to_money(item.unit_price),
            "discount": to_money(item.discount),
            "line_total": lt,
            "sort_order": idx - 1,
        })
    return prepared


def _set_items(db: Session, quote: Quotation, items_in) -> None:
    """Replace all items on the quote (delete existing, insert new)."""
    for existing in list(quote.items):
        db.delete(existing)
    db.flush()

    prepared = _build_items(items_in)
    for row in prepared:
        db.add(QuotationItem(quotation_id=quote.id, **row))

    totals = sale_totals(
        (r["quantity"], r["unit_price"], r["discount"]) for r in prepared
    )
    quote.subtotal = totals.subtotal
    quote.discount_total = totals.discount_total
    quote.total_amount = totals.total_amount


def _get_stage_by_slug(db: Session, slug: str, contact_type: str) -> PipelineStage:
    stage = db.scalar(
        select(PipelineStage).where(
            PipelineStage.slug == slug,
            PipelineStage.contact_type == contact_type,
            PipelineStage.is_active == 1,
        )
    )
    if stage is None:
        raise HTTPException(
            status_code=500,
            detail=f"Pipeline stage '{slug}' not found — check tenant provisioning.",
        )
    return stage


def _move_contact_stage(db: Session, contact_id: int, slug: str, employee_id: int) -> None:
    """Append a new lead_stage_log row for the contact without a full HTTP call."""
    contact = db.get(Contact, contact_id)
    if contact is None:
        return  # contact deleted; skip the stage move

    contact_type = contact.contact_type or "consumer"
    stage = _get_stage_by_slug(db, slug, contact_type)

    # Idempotent: don't log if already in this stage.
    latest = db.scalar(
        select(LeadStage)
        .where(LeadStage.contact_id == contact_id)
        .order_by(LeadStage.changed_at.desc(), LeadStage.id.desc())
        .limit(1)
    )
    if latest and latest.stage_id == stage.id:
        return  # already there, no-op

    old_stage = None
    if latest:
        ps = db.get(PipelineStage, latest.stage_id)
        old_stage = ps.slug if ps else None

    db.add(LeadStage(
        contact_id=contact_id,
        stage_id=stage.id,
        changed_by=employee_id,
        changed_at=_now_utc(),
    ))
    add_log(db, "contact", contact_id, "stage_changed", employee_id, old_stage, slug)


def _get_contact_or_422(db: Session, contact_id: int) -> Contact:
    contact = db.scalar(
        select(Contact).where(Contact.id == contact_id, Contact.deleted_at.is_(None))
    )
    if contact is None:
        raise HTTPException(status_code=422, detail="Contact not found.")
    return contact


# ── Public CRUD ──────────────────────────────────────────────────────────────

def create_quote(db: Session, employee: Employee, body) -> Quotation:
    """Create a draft quote. Access check is in the route."""
    if not body.items:
        raise HTTPException(status_code=422, detail="A quote must have at least one item.")

    contact = _get_contact_or_422(db, body.contact_id)
    if contact.contact_type != "consumer":
        raise HTTPException(status_code=422, detail="Quotations are for consumer contacts only.")

    now = _now_utc()
    year = now.astimezone(IST).year

    quote = Quotation(
        quote_no=next_quote_no(db, year),
        contact_id=body.contact_id,
        lead_id=body.lead_id,
        created_by=employee.id,
        updated_by=employee.id,
        status="draft",
        valid_until=body.valid_until,
        notes=(body.notes or "").strip() or None,
        created_at=now,
        updated_at=now,
    )
    db.add(quote)
    db.flush()  # get quote.id

    _set_items(db, quote, body.items)
    add_log(db, "quotation", quote.id, "created", employee.id, None, quote.quote_no)
    db.commit()
    db.refresh(quote)
    return quote


def update_quote(db: Session, employee: Employee, quote: Quotation, body) -> Quotation:
    """Update a draft quote's items/notes/valid_until. Access + status check in the route."""
    now = _now_utc()
    quote.updated_by = employee.id
    quote.updated_at = now

    if body.items is not None:
        _set_items(db, quote, body.items)
    if body.notes is not None:
        quote.notes = body.notes.strip() or None
    if body.valid_until is not None:
        quote.valid_until = body.valid_until

    add_log(db, "quotation", quote.id, "updated", employee.id, None, None)
    db.commit()
    db.refresh(quote)
    return quote


def send_quote(db: Session, employee: Employee, quote: Quotation) -> Quotation:
    """Mark quote as Sent. Must be in draft."""
    if quote.status != "draft":
        raise HTTPException(status_code=409, detail="Only a draft quote can be marked as sent.")
    now = _now_utc()
    quote.status = "sent"
    quote.sent_at = now
    quote.updated_by = employee.id
    quote.updated_at = now
    add_log(db, "quotation", quote.id, "sent", employee.id, "draft", "sent")
    db.commit()
    db.refresh(quote)
    return quote


def accept_quote(db: Session, employee: Employee, quote: Quotation) -> Quotation:
    """Mark quote as Accepted and move contact to 'won'. Must be in sent."""
    effective = _effective_status(quote)
    if effective != "sent":
        raise HTTPException(
            status_code=409,
            detail=f"Only a sent quote can be accepted (current status: {effective}).",
        )
    now = _now_utc()
    quote.status = "accepted"
    quote.accepted_at = now
    quote.updated_by = employee.id
    quote.updated_at = now
    _move_contact_stage(db, quote.contact_id, "won", employee.id)
    add_log(db, "quotation", quote.id, "accepted", employee.id, "sent", "accepted")
    db.commit()
    db.refresh(quote)
    return quote


def reject_quote(db: Session, employee: Employee, quote: Quotation, reason: str) -> Quotation:
    """Mark quote as Rejected and keep contact in 'negotiation'. Must be in sent."""
    effective = _effective_status(quote)
    if effective != "sent":
        raise HTTPException(
            status_code=409,
            detail=f"Only a sent quote can be rejected (current status: {effective}).",
        )
    reason = reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="reject_reason is required.")
    now = _now_utc()
    quote.status = "rejected"
    quote.reject_reason = reason
    quote.rejected_at = now
    quote.updated_by = employee.id
    quote.updated_at = now
    _move_contact_stage(db, quote.contact_id, "negotiation", employee.id)
    add_log(db, "quotation", quote.id, "rejected", employee.id, "sent", "rejected")
    db.commit()
    db.refresh(quote)
    return quote


def delete_quote(db: Session, employee: Employee, quote: Quotation) -> Quotation:
    """Soft-delete a draft quote (sets status = 'deleted'). Must be in draft."""
    if quote.status != "draft":
        raise HTTPException(status_code=409, detail="Only draft quotes can be deleted.")
    now = _now_utc()
    quote.status = "deleted"
    quote.updated_by = employee.id
    quote.updated_at = now
    add_log(db, "quotation", quote.id, "deleted", employee.id, "draft", "deleted")
    db.commit()
    db.refresh(quote)
    return quote


def convert_to_sale(db: Session, employee: Employee, quote: Quotation) -> Quotation:
    """Create a Sale from an accepted quote and link it back. Must be accepted with no existing sale."""
    if quote.status != "accepted":
        raise HTTPException(status_code=409, detail="Only an accepted quote can be converted to a sale.")
    if quote.sale_id is not None:
        raise HTTPException(status_code=409, detail="This quote has already been converted to a sale.")

    # Allocate sale_no via sale_sequences, re-using the sale module's pattern.
    from models.sale_sequence import SaleSequence
    from sqlalchemy.exc import IntegrityError as _IntegrityError

    now = _now_utc()
    year = now.astimezone(IST).year

    # Determine branch_id: use contact's branch, then employee's, then raise.
    contact = db.get(Contact, quote.contact_id)
    branch_id = (contact.branch_id if contact else None) or employee.branch_id
    if branch_id is None:
        raise HTTPException(
            status_code=422,
            detail="Cannot convert to a sale: no branch found on the contact or your account.",
        )

    # Allocate the sale_no (mirrors sale_create_service._next_sale_no).
    seq_row = db.scalar(
        select(SaleSequence)
        .where(SaleSequence.branch_id == branch_id, SaleSequence.year == year)
        .with_for_update()
    )
    if seq_row is None:
        try:
            with db.begin_nested():
                db.add(SaleSequence(branch_id=branch_id, year=year, last_no=0))
                db.flush()
        except _IntegrityError:
            pass
        seq_row = db.scalar(
            select(SaleSequence)
            .where(SaleSequence.branch_id == branch_id, SaleSequence.year == year)
            .with_for_update()
        )
    seq_row.last_no += 1
    sale_no = f"{year}-B{branch_id:03d}-{seq_row.last_no:05d}"

    sale = Sale(
        sale_no=sale_no,
        contact_id=quote.contact_id,
        lead_id=quote.lead_id,
        branch_id=branch_id,
        source="pipeline",
        order_status="placed",
        subtotal=quote.subtotal,
        discount_total=quote.discount_total,
        total_amount=quote.total_amount,
        sold_at=now,
        created_by=employee.id,
        created_at=now,
        notes=f"Converted from quotation {quote.quote_no}",
    )
    db.add(sale)
    db.flush()  # get sale.id

    for item in quote.items:
        db.add(SaleItem(
            sale_id=sale.id,
            product_id=item.product_id,
            product_name=item.product_name,
            quantity=item.quantity,
            unit_price=item.unit_price,
            discount=item.discount,
            line_total=item.line_total,
        ))

    quote.sale_id = sale.id
    quote.updated_by = employee.id
    quote.updated_at = now

    add_log(db, "quotation", quote.id, "converted_to_sale", employee.id, None, str(sale.id))
    add_log(db, "sale", sale.id, "created", employee.id, None, sale_no)
    db.commit()
    db.refresh(quote)
    return quote


# ── List and read ────────────────────────────────────────────────────────────

def get_quote(db: Session, quote_id: int) -> Quotation | None:
    return db.get(Quotation, quote_id)


def list_quotes(
    db: Session,
    employee,
    *,
    contact_id: int | None = None,
    status: str | None = None,
    page: int = 1,
    limit: int = 20,
) -> tuple[list[dict], int]:
    """Return (rows, total) for the quote list. Each row is a dict for the response schema."""
    from services.quote_access import apply_quote_scope

    stmt = select(Quotation).where(Quotation.status != "deleted")
    stmt = apply_quote_scope(stmt, employee, db)

    if contact_id is not None:
        stmt = stmt.where(Quotation.contact_id == contact_id)
    if status is not None and status != "expired":
        stmt = stmt.where(Quotation.status == status)

    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(
        stmt.order_by(Quotation.created_at.desc()).offset((page - 1) * limit).limit(limit)
    ).all()

    # Eager-load contact names and creator names for the list response.
    result = []
    for q in rows:
        effective = _effective_status(q)
        # Apply post-filter for 'expired' (derived) status.
        if status == "expired" and effective != "expired":
            continue
        contact = db.get(Contact, q.contact_id)
        contact_name = contact.name if contact else ""
        creator = db.get(Employee, q.created_by) if q.created_by else None
        creator_name = f"{creator.first_name or ''} {creator.last_name or ''}".strip() if creator else ""
        result.append({
            "id": q.id,
            "quote_no": q.quote_no,
            "contact_id": q.contact_id,
            "contact_name": contact_name,
            "status": effective,
            "total_amount": q.total_amount,
            "valid_until": q.valid_until,
            "created_by": q.created_by,
            "created_by_name": creator_name,
            "created_at": q.created_at,
            "sale_id": q.sale_id,
        })
    return result, total or 0


def build_quote_response(db: Session, quote: Quotation) -> dict:
    """Build the full QuotationResponse dict from a Quotation ORM object."""
    effective = _effective_status(quote)
    contact = db.get(Contact, quote.contact_id)
    contact_name = contact.name if contact else ""
    creator = db.get(Employee, quote.created_by) if quote.created_by else None
    creator_name = f"{creator.first_name or ''} {creator.last_name or ''}".strip() if creator else ""

    items = [
        {
            "id": it.id,
            "product_id": it.product_id,
            "product_name": it.product_name,
            "quantity": it.quantity,
            "unit_price": it.unit_price,
            "discount": it.discount,
            "line_total": it.line_total,
            "sort_order": it.sort_order,
        }
        for it in quote.items
    ]
    return {
        "id": quote.id,
        "quote_no": quote.quote_no,
        "contact_id": quote.contact_id,
        "contact_name": contact_name,
        "lead_id": quote.lead_id,
        "created_by": quote.created_by,
        "created_by_name": creator_name,
        "status": effective,
        "valid_until": quote.valid_until,
        "notes": quote.notes,
        "reject_reason": quote.reject_reason,
        "subtotal": quote.subtotal,
        "discount_total": quote.discount_total,
        "total_amount": quote.total_amount,
        "sent_at": quote.sent_at,
        "accepted_at": quote.accepted_at,
        "rejected_at": quote.rejected_at,
        "created_at": quote.created_at,
        "sale_id": quote.sale_id,
        "items": items,
    }
