"""
Lead tasks — every follow-up (interactions with kind='task' on leads) in one list, for the Tasks page.

ENDPOINT:
    GET /lead-tasks?bucket=today|overdue|upcoming|completed&assigned_to=&q=&skip=&limit=
        &due_date=YYYY-MM-DD&activity_type=&priority=&status=&contact_type=consumer|partner|lead
    The extra filters narrow the list and the bucket counts together. `due_date` is an IST calendar day.
    contact_type=lead means the lead is not converted yet (no linked contact).

BUCKETS (IST calendar days, business_time.py):
    today      open and due within today (includes tasks already late today)
    overdue    open and due_at < now
    upcoming   open and due after today (or with no due time)
    completed  completed, newest first

ACCESS:
    Staff always see only their own tasks (assigned_to is forced to them).
    Admin and manager (see_all_records) see everyone's, optionally filtered by assigned_to.

`/tasks` is a legacy contact endpoint, hence the different path.
"""
import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from auth import get_current_user, get_tenant_db
from business_time import ist_day_bounds, today_ist
from models.contact import Contact
from models.employee import Employee
from models.interaction import Interaction
from models.lead import Lead
from routes.lead_interactions import _enrich_many
from services import lead_access

router = APIRouter(tags=["lead-tasks"], dependencies=[Depends(get_current_user)])

Bucket = Literal["today", "overdue", "upcoming", "completed"]
BUCKETS: tuple[str, ...] = ("today", "overdue", "upcoming", "completed")


def _db_time(db: Session, value: datetime.datetime) -> datetime.datetime:
    """A naive-UTC instant in the form the database compares correctly: aware for PostgreSQL, naive for SQLite."""
    if db.get_bind().dialect.name == "sqlite":
        return value
    return value.replace(tzinfo=datetime.timezone.utc)


def _conditions(db: Session) -> dict[str, object]:
    now = _db_time(db, datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None))
    start, end = (_db_time(db, t) for t in ist_day_bounds(today_ist()))
    open_ = Interaction.status != "completed"
    return {
        "today": and_(open_, Interaction.due_at >= start, Interaction.due_at < end),
        "overdue": and_(open_, Interaction.due_at < now),
        "upcoming": and_(open_, or_(Interaction.due_at >= end, Interaction.due_at.is_(None))),
        "completed": Interaction.status == "completed",
    }


def _extra_filters(
    db: Session,
    due_date: datetime.date | None,
    activity_type: str | None,
    priority: str | None,
    status: str | None,
    contact_type: str | None,
) -> list:
    """Optional narrowing filters chosen on the Tasks page."""
    filters = []
    if due_date is not None:
        start, end = (_db_time(db, t) for t in ist_day_bounds(due_date))
        filters.append(and_(Interaction.due_at >= start, Interaction.due_at < end))
    if activity_type:
        filters.append(Interaction.activity_type == activity_type)
    if priority:
        filters.append(Interaction.priority == priority)
    if status:
        filters.append(Interaction.status == status)
    if contact_type == "lead":
        # Leads not converted yet: lead rows with no linked contact (contact rows never match).
        filters.append(and_(Interaction.entity_type == "lead", Lead.contact_id.is_(None)))
    elif contact_type in ("consumer", "partner"):
        filters.append(Contact.contact_type == contact_type)
    return filters


def _base_filters(current_user: Employee, assigned_to: int | None, q: str | None) -> list:
    """
    Tasks on leads and on contacts.

    Lead tasks: staff see tasks assigned to them (existing rule).
    Contact tasks: the same visibility as the contact list (services/contacts list rule):
    the contact is assigned to or created by the employee, or they hold an open task on it.
    """
    is_lead_task = and_(Interaction.entity_type == "lead", Lead.deleted_at.is_(None))
    is_contact_task = and_(Interaction.entity_type == "contact", Contact.deleted_at.is_(None))
    filters = [Interaction.kind == "task", or_(is_lead_task, is_contact_task)]
    if not lead_access.is_head(current_user):
        me = current_user.id
        filters.append(or_(
            and_(Interaction.entity_type == "lead", Interaction.assigned_to == me),
            and_(
                Interaction.entity_type == "contact",
                or_(
                    Contact.assigned_to == me,
                    Contact.created_by == me,
                    Contact.id.in_(lead_access.open_task_contact_ids_for(me)),
                ),
            ),
        ))
    elif assigned_to is not None:
        filters.append(Interaction.assigned_to == assigned_to)
    term = (q or "").strip()
    if term:
        like = f"%{term.lower()}%"
        party_name = case(
            (Interaction.entity_type == "contact", func.coalesce(Contact.name, "")),
            else_=func.coalesce(Lead.first_name, "") + " " + func.coalesce(Lead.last_name, ""),
        )
        party_phone = case(
            (Interaction.entity_type == "contact", func.coalesce(Contact.phone, "")),
            else_=func.coalesce(Lead.phone, ""),
        )
        filters.append(or_(
            func.lower(party_name).like(like),
            func.lower(party_phone).like(like),
            func.lower(func.coalesce(Interaction.title, "")).like(like),
        ))
    return filters


def _joined(stmt):
    """
    Attach the task's party: its lead (lead tasks) or its contact (contact tasks), and the lead's
    linked contact. Outer joins, one row per task, so counts stay exact.
    """
    return (
        stmt.outerjoin(Lead, and_(Lead.id == Interaction.entity_id, Interaction.entity_type == "lead"))
        .outerjoin(Contact, Contact.id == case(
            (Interaction.entity_type == "contact", Interaction.entity_id),
            else_=Lead.contact_id,
        ))
    )


def _completed_at_subquery():
    """Latest completion time per task, from the activity logs linked through parent_task_id."""
    log = Interaction.__table__.alias("completion_log")
    return (
        select(log.c.parent_task_id.label("task_id"), func.max(func.coalesce(log.c.logged_at, log.c.created_at)).label("completed_at"))
        .where(log.c.kind == "log", log.c.parent_task_id.is_not(None))
        .group_by(log.c.parent_task_id)
        .subquery()
    )


@router.get("/lead-tasks", summary="Follow-ups across all leads, grouped for the Tasks page")
def list_lead_tasks(
    bucket: Bucket = Query("today"),
    assigned_to: int | None = Query(None, description="Admin/manager only; ignored for staff"),
    q: str | None = Query(None, max_length=100, description="Search lead name, phone or task title"),
    due_date: datetime.date | None = Query(None, description="Only tasks due on this IST calendar day"),
    activity_type: str | None = Query(None, max_length=50, description="Task type, e.g. phone_call"),
    priority: str | None = Query(None, max_length=20, description="high | medium | low | none"),
    status: str | None = Query(None, max_length=20, description="todo | inprogress | completed"),
    contact_type: Literal["consumer", "partner", "lead"] | None = Query(None, description="Linked contact type; lead = not converted"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    filters = _base_filters(current_user, assigned_to, q)
    filters += _extra_filters(db, due_date, activity_type, priority, status, contact_type)
    conditions = _conditions(db)

    def _from():
        return _joined(select(Interaction)).where(*filters)

    summary = {}
    for name in BUCKETS:
        count_q = _joined(select(func.count()).select_from(Interaction)).where(*filters, conditions[name])
        summary[name] = db.scalar(count_q) or 0

    query = _from().where(conditions[bucket])
    if bucket == "completed":
        done = _completed_at_subquery()
        query = query.outerjoin(done, done.c.task_id == Interaction.id).order_by(
            func.coalesce(done.c.completed_at, Interaction.created_at).desc(), Interaction.id.desc()
        )
    else:
        # Oldest due first; tasks without a due time go last.
        query = query.order_by(Interaction.due_at.is_(None), Interaction.due_at.asc(), Interaction.id.asc())
    rows = list(db.scalars(query.offset(skip).limit(limit)).all())

    items = _enrich_many(db, rows)
    leads = {}
    lead_ids = {r.entity_id for r in rows if r.entity_type == "lead"}
    if lead_ids:
        leads = {l.id: l for l in db.scalars(select(Lead).where(Lead.id.in_(lead_ids))).all()}
    contacts = {}
    contact_ids = {r.entity_id for r in rows if r.entity_type == "contact"}
    if contact_ids:
        contacts = {c.id: c for c in db.scalars(select(Contact).where(Contact.id.in_(contact_ids))).all()}
    for item in items:
        if item["entity_type"] == "contact":
            # Contact follow-up: the contact's own name and phone; no lead fields.
            contact = contacts.get(item["entity_id"])
            item["contact_name"] = (contact.name if contact else None) or f"Contact #{item['entity_id']}"
            item["contact_phone"] = contact.phone if contact else None
            # Same keys as lead rows so the Tasks table renders both the same way.
            item["lead_name"] = item["contact_name"]
            item["lead_phone"] = item["contact_phone"]
            item["lead_status"] = None
            continue
        lead = leads.get(item["entity_id"])
        name = " ".join(p for p in ((lead.first_name, lead.last_name) if lead else ()) if p)
        item["lead_name"] = name or f"Lead #{item['entity_id']}"
        item["lead_phone"] = lead.phone if lead else None
        item["lead_status"] = lead.status if lead else None

    return {"items": items, "total": summary[bucket], "skip": skip, "limit": limit, "bucket": bucket, "summary": summary}
