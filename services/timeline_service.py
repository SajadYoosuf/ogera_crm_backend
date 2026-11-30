"""Timeline (history) rows for a lead or a contact, newest first.

Both entities write to `record_logs` through services/record_log_service.add_log. This module turns
those rows into the timeline shape the web app renders. Access checks stay in the routes; this module
only reads.

OUTPUT ROW
    {id, action, label, detail, actor_name, old_value, new_value, created_at}
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from models.employee import Employee
from models.record_log import RecordLog

TIMELINE_LABELS = {
    "status_changed": "Status changed",
    "stage_changed": "Stage changed",
    "converted": "Converted to contact",
    "activity_logged": "Activity logged",
    "task_created": "Follow-up scheduled",
    "task_completed": "Follow-up completed",
    "task_status_changed": "Follow-up status changed",
    "task_rescheduled": "Follow-up rescheduled",
    "task_reassigned": "Follow-up reassigned",
    "task_deleted": "Follow-up deleted",
    "log_deleted": "Activity deleted",
}

# Rows whose new_value holds an employee id.
_ASSIGNEE_ACTIONS = frozenset({"assigned", "task_reassigned"})


# Per-entity wording for the rows that name the record itself.
_ENTITY_LABELS = {
    "lead": {"created": "Lead created", "edited": "Lead edited", "assigned": "Lead assigned"},
    "contact": {"created": "Contact created", "edited": "Contact edited", "assigned": "Contact assigned"},
}


def label_for(entity_type: str, action: str) -> str | None:
    """Human label for a record_logs action, or None when the action has no mapped wording."""
    return _ENTITY_LABELS.get(entity_type, {}).get(action) or TIMELINE_LABELS.get(action)


def _label(entity_type: str, action: str) -> str:
    return label_for(entity_type, action) or action.replace("_", " ").capitalize()


def _assignee_ids(rows: list[RecordLog]) -> set[int]:
    ids = {r.actor_id for r in rows if r.actor_id}
    ids |= {int(r.new_value) for r in rows if r.action in _ASSIGNEE_ACTIONS and r.new_value and r.new_value.isdigit()}
    return ids


def _names(db: Session, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    return {r.id: r.name for r in db.execute(select(Employee.id, Employee.name).where(Employee.id.in_(ids))).all()}


def _detail(row: RecordLog, names: dict[int, str]) -> str | None:
    if row.action in _ASSIGNEE_ACTIONS:
        if not row.new_value:
            return "Unassigned"
        assignee = names.get(int(row.new_value)) if row.new_value.isdigit() else None
        return f"Assigned to {assignee}" if assignee else "Assigned to an employee"
    if row.action == "stage_changed":
        parts = []
        if row.old_value:
            parts.append(row.old_value.replace("_", " ").capitalize())
        if row.new_value:
            parts.append(row.new_value.replace("_", " ").capitalize())
        return " → ".join(parts) if parts else None
    return None


def build_timeline(db: Session, entity_type: str, entity_id: int) -> list[dict]:
    """Return the record_logs rows for one lead or contact, newest first, shaped for the timeline UI."""
    rows = list(db.scalars(
        select(RecordLog)
        .where(RecordLog.entity_type == entity_type, RecordLog.entity_id == entity_id)
        .order_by(RecordLog.created_at.desc(), RecordLog.id.desc())
    ).all())
    names = _names(db, _assignee_ids(rows))
    return [
        {
            "id": r.id,
            "action": r.action,
            "label": _label(entity_type, r.action),
            "detail": _detail(r, names),
            "actor_name": names.get(r.actor_id),
            "old_value": r.old_value,
            "new_value": r.new_value,
            "created_at": r.created_at,
        }
        for r in rows
    ]
