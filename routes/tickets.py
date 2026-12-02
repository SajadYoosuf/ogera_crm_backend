"""
Tickets router — Support ticketing MVP endpoints.

ROUTE OVERVIEW:
    GET    /tickets/stats           — counts by status + overdue
    GET    /tickets                 — list (filterable: status, priority, assignee, date range)
    POST   /tickets                 — create ticket, optionally link to contact
    GET    /tickets/{id}            — full ticket with comments and history
    PATCH  /tickets/{id}            — update status, priority, category, subject
    POST   /tickets/{id}/assign     — assign or reassign (manager/admin or self-assign from open)
    POST   /tickets/{id}/comments   — add comment (internal or external)
    GET    /tickets/{id}/comments   — list comments on a ticket

AUTH:
    Every endpoint requires a valid JWT (Depends(get_current_user)).
    Status transitions and reassignment are gated by role (see business rules below).

BUSINESS RULES:
    - SLA clock starts at 'open'; pauses at 'pending'; resumes at 'in_progress'.
    - Only manager/admin can reassign to another agent; any agent can self-assign from 'open'.
    - Closed tickets are read-only.
    - sla_breached is set on read (not stored real-time): a ticket is overdue when
      created_at + sla_policy.resolution_hours < now and status not in (resolved, closed).
"""

import datetime
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from auth import get_current_user, get_tenant_db
from models.employee import Employee
from models.ticket import SLAPolicy, Ticket, TicketAssignment, TicketComment, TicketStatusHistory
from schemas.ticket import (
    TicketAssignRequest,
    TicketCommentCreate,
    TicketCommentResponse,
    TicketCreate,
    TicketListResponse,
    TicketResponse,
    TicketStatsResponse,
    TicketUpdate,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/tickets",
    tags=["tickets"],
    dependencies=[Depends(get_current_user)],
)

_SLA_HOURS: dict[str, int] = {"low": 72, "medium": 24, "high": 8, "urgent": 4}

TERMINAL_STATUSES = {"resolved", "closed"}
VALID_STATUSES = {"open", "in_progress", "pending", "resolved", "closed"}


# ── Helpers ────────────────────────────────────────────────────────────────────

def _load_sla_hours(db: Session) -> dict[str, int]:
    """Read resolution_hours per priority from sla_policies; fall back to defaults."""
    rows = db.execute(select(SLAPolicy.priority, SLAPolicy.resolution_hours)).all()
    if rows:
        return {r.priority: r.resolution_hours for r in rows}
    return dict(_SLA_HOURS)


def _is_overdue(ticket: Ticket, sla_hours: dict[str, int]) -> bool:
    if ticket.status in TERMINAL_STATUSES:
        return False
    hours = sla_hours.get(ticket.priority, 24)
    deadline = ticket.created_at + datetime.timedelta(hours=hours)
    now = datetime.datetime.now(datetime.timezone.utc)
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=datetime.timezone.utc)
    return now > deadline


def _enrich(ticket: Ticket, sla_hours: dict[str, int]) -> TicketResponse:
    """Convert ORM row to response schema, adding display names and age."""
    now = datetime.datetime.now(datetime.timezone.utc)
    created = ticket.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=datetime.timezone.utc)

    contact_name = None
    contact_phone = None
    if ticket.contact:
        contact_name = getattr(ticket.contact, "name", None)
        contact_phone = getattr(ticket.contact, "phone", None)

    return TicketResponse(
        id=ticket.id,
        ticket_number=ticket.ticket_number,
        subject=ticket.subject,
        description=ticket.description,
        status=ticket.status,
        priority=ticket.priority,
        category=ticket.category,
        contact_id=ticket.contact_id,
        assigned_to=ticket.assigned_to,
        created_by=ticket.created_by,
        sla_breached=_is_overdue(ticket, sla_hours),
        resolved_at=ticket.resolved_at,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        contact_name=contact_name,
        contact_phone=contact_phone,
        assignee_name=ticket.assignee.name if ticket.assignee else None,
        creator_name=ticket.creator.name if ticket.creator else None,
        age_seconds=int((now - created).total_seconds()),
    )


def _get_ticket_or_404(ticket_id: int, db: Session) -> Ticket:
    ticket = db.get(Ticket, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found.")
    return ticket


def _assert_not_closed(ticket: Ticket):
    if ticket.status == "closed":
        raise HTTPException(status_code=409, detail="Closed tickets are read-only.")


def _record_status_change(db: Session, ticket: Ticket, from_status: str, to_status: str, actor_id: int | None):
    db.add(TicketStatusHistory(
        ticket_id=ticket.id,
        from_status=from_status,
        to_status=to_status,
        changed_by_id=actor_id,
    ))


# ── Stats ──────────────────────────────────────────────────────────────────────

@router.get("/stats", response_model=TicketStatsResponse, summary="Ticket counts by status")
def ticket_stats(
    db: Session = Depends(get_tenant_db),
):
    """Return per-status counts and an overdue count. Used by the dashboard widget."""
    rows = db.execute(
        select(Ticket.status, func.count(Ticket.id))
        .group_by(Ticket.status)
    ).all()
    counts = {row[0]: row[1] for row in rows}

    sla_hours = _load_sla_hours(db)
    # Count overdue: open/in_progress/pending tickets past their SLA deadline
    all_active = db.execute(
        select(Ticket).where(Ticket.status.notin_(["resolved", "closed"]))
    ).scalars().all()
    overdue = sum(1 for t in all_active if _is_overdue(t, sla_hours))

    return TicketStatsResponse(
        open=counts.get("open", 0),
        in_progress=counts.get("in_progress", 0),
        pending=counts.get("pending", 0),
        resolved=counts.get("resolved", 0),
        closed=counts.get("closed", 0),
        overdue=overdue,
    )


# ── List ───────────────────────────────────────────────────────────────────────

@router.get("", response_model=TicketListResponse, summary="List tickets")
def list_tickets(
    status: str | None = Query(None, description="Filter: open|in_progress|pending|resolved|closed"),
    priority: str | None = Query(None, description="Filter: low|medium|high|urgent"),
    assigned_to: int | None = Query(None, description="Filter by assigned employee id"),
    contact_id: int | None = Query(None, description="Filter by contact id"),
    date_from: datetime.date | None = Query(None, description="Created on or after this date"),
    date_to: datetime.date | None = Query(None, description="Created on or before this date"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_tenant_db),
):
    q = select(Ticket).options(
        joinedload(Ticket.contact),
        joinedload(Ticket.assignee),
        joinedload(Ticket.creator),
    )

    if status:
        q = q.where(Ticket.status == status)
    if priority:
        q = q.where(Ticket.priority == priority)
    if assigned_to is not None:
        q = q.where(Ticket.assigned_to == assigned_to)
    if contact_id is not None:
        q = q.where(Ticket.contact_id == contact_id)
    if date_from:
        q = q.where(Ticket.created_at >= datetime.datetime.combine(date_from, datetime.time.min))
    if date_to:
        q = q.where(Ticket.created_at < datetime.datetime.combine(date_to + datetime.timedelta(days=1), datetime.time.min))

    # Unassigned tickets first, then newest
    q = q.order_by(Ticket.assigned_to.is_(None).desc(), Ticket.created_at.desc())

    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    tickets = db.execute(q.offset(skip).limit(limit)).scalars().unique().all()

    sla_hours = _load_sla_hours(db)
    return TicketListResponse(
        items=[_enrich(t, sla_hours) for t in tickets],
        total=total,
        skip=skip,
        limit=limit,
    )


# ── Create ─────────────────────────────────────────────────────────────────────

@router.post("", response_model=TicketResponse, status_code=201, summary="Create ticket")
def create_ticket(
    body: TicketCreate,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    ticket = Ticket(
        subject=body.subject,
        description=body.description,
        status="open",
        priority=body.priority,
        category=body.category,
        contact_id=body.contact_id,
        assigned_to=body.assignee_id,
        created_by=current_user.id,
    )
    db.add(ticket)
    db.flush()  # get the id before writing history

    db.add(TicketStatusHistory(
        ticket_id=ticket.id,
        from_status=None,
        to_status="open",
        changed_by_id=current_user.id,
    ))

    if body.assignee_id:
        db.add(TicketAssignment(
            ticket_id=ticket.id,
            assignee_id=body.assignee_id,
            assigned_by_id=current_user.id,
        ))

    db.commit()
    db.refresh(ticket)

    # Reload with relationships
    ticket = db.execute(
        select(Ticket)
        .options(joinedload(Ticket.contact), joinedload(Ticket.assignee), joinedload(Ticket.creator))
        .where(Ticket.id == ticket.id)
    ).scalars().unique().one()

    sla_hours = _load_sla_hours(db)
    return _enrich(ticket, sla_hours)


# ── Detail ─────────────────────────────────────────────────────────────────────

@router.get("/{ticket_id}", response_model=TicketResponse, summary="Get ticket detail")
def get_ticket(
    ticket_id: int,
    db: Session = Depends(get_tenant_db),
):
    ticket = db.execute(
        select(Ticket)
        .options(
            joinedload(Ticket.contact),
            joinedload(Ticket.assignee),
            joinedload(Ticket.creator),
        )
        .where(Ticket.id == ticket_id)
    ).scalars().unique().first()

    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found.")

    sla_hours = _load_sla_hours(db)
    return _enrich(ticket, sla_hours)


# ── Update ─────────────────────────────────────────────────────────────────────

@router.patch("/{ticket_id}", response_model=TicketResponse, summary="Update ticket")
def update_ticket(
    ticket_id: int,
    body: TicketUpdate,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    ticket = _get_ticket_or_404(ticket_id, db)
    _assert_not_closed(ticket)

    if body.status and body.status not in VALID_STATUSES:
        raise HTTPException(status_code=422, detail=f"Status must be one of: {', '.join(sorted(VALID_STATUSES))}")

    old_status = ticket.status

    if body.subject is not None:
        ticket.subject = body.subject
    if body.description is not None:
        ticket.description = body.description
    if body.priority is not None:
        ticket.priority = body.priority
    if body.category is not None:
        ticket.category = body.category
    if body.status is not None and body.status != old_status:
        ticket.status = body.status
        if body.status in ("resolved", "closed") and ticket.resolved_at is None:
            ticket.resolved_at = datetime.datetime.now(datetime.timezone.utc)
        _record_status_change(db, ticket, old_status, body.status, current_user.id)

    db.commit()
    db.refresh(ticket)

    ticket = db.execute(
        select(Ticket)
        .options(joinedload(Ticket.contact), joinedload(Ticket.assignee), joinedload(Ticket.creator))
        .where(Ticket.id == ticket_id)
    ).scalars().unique().one()

    sla_hours = _load_sla_hours(db)
    return _enrich(ticket, sla_hours)


# ── Assign ─────────────────────────────────────────────────────────────────────

@router.post("/{ticket_id}/assign", response_model=TicketResponse, summary="Assign or reassign ticket")
def assign_ticket(
    ticket_id: int,
    body: TicketAssignRequest,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    """
    Self-assign: any agent can claim an open (unassigned) ticket.
    Reassign: only manager or admin can assign to another agent.
    """
    ticket = _get_ticket_or_404(ticket_id, db)
    _assert_not_closed(ticket)

    role = getattr(current_user, "_role_slug", None)
    is_privileged = role in ("admin", "manager")
    is_self_assign = body.assignee_id == current_user.id or body.assignee_id is None

    # Self-assign from open: allowed for any agent
    # Reassign to someone else: manager/admin only
    if not is_self_assign and not is_privileged:
        raise HTTPException(status_code=403, detail="Only managers and admins can assign tickets to other agents.")

    old_status = ticket.status
    ticket.assigned_to = body.assignee_id

    # Transition open → in_progress on first assignment
    if body.assignee_id and ticket.status == "open":
        ticket.status = "in_progress"
        _record_status_change(db, ticket, old_status, "in_progress", current_user.id)

    db.add(TicketAssignment(
        ticket_id=ticket.id,
        assignee_id=body.assignee_id,
        assigned_by_id=current_user.id,
    ))

    db.commit()
    db.refresh(ticket)

    ticket = db.execute(
        select(Ticket)
        .options(joinedload(Ticket.contact), joinedload(Ticket.assignee), joinedload(Ticket.creator))
        .where(Ticket.id == ticket_id)
    ).scalars().unique().one()

    sla_hours = _load_sla_hours(db)
    return _enrich(ticket, sla_hours)


# ── Comments ───────────────────────────────────────────────────────────────────

@router.post("/{ticket_id}/comments", response_model=TicketCommentResponse, status_code=201, summary="Add comment")
def add_comment(
    ticket_id: int,
    body: TicketCommentCreate,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_tenant_db),
):
    ticket = _get_ticket_or_404(ticket_id, db)
    _assert_not_closed(ticket)

    comment = TicketComment(
        ticket_id=ticket_id,
        author_id=current_user.id,
        body=body.body,
        is_internal=body.is_internal,
    )
    db.add(comment)
    db.commit()
    db.refresh(comment)

    return TicketCommentResponse(
        id=comment.id,
        ticket_id=comment.ticket_id,
        author_id=comment.author_id,
        body=comment.body,
        is_internal=comment.is_internal,
        created_at=comment.created_at,
        author_name=current_user.name,
    )


@router.get("/{ticket_id}/comments", response_model=list[TicketCommentResponse], summary="List comments")
def list_comments(
    ticket_id: int,
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    _get_ticket_or_404(ticket_id, db)

    rows = db.execute(
        select(TicketComment)
        .options(joinedload(TicketComment.author))
        .where(TicketComment.ticket_id == ticket_id)
        .order_by(TicketComment.created_at.asc())
    ).scalars().unique().all()

    return [
        TicketCommentResponse(
            id=c.id,
            ticket_id=c.ticket_id,
            author_id=c.author_id,
            body=c.body,
            is_internal=c.is_internal,
            created_at=c.created_at,
            author_name=c.author.name if c.author else None,
        )
        for c in rows
    ]
