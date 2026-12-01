"""
"Won, no sale yet" lookups for the pipeline (DB-14). Nothing is stored: a contact's sale is
pending when its latest `won` row in lead_stage_log has no sales row created after it.

Used by:
    - POST /contacts/{id}/stage (BE-23) to decide whether to ask for a sale
    - POST /sales with source "pipeline" (BE-25) to require a won row
    - the contacts list and stage reads, to show the "Sale pending" badge
"""

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from models.lead_stage import LeadStage
from models.pipeline_stage import PipelineStage
from models.sale import Sale


def has_won_log(db: Session, contact_id: int) -> bool:
    """True when the contact has ever been moved to the `won` stage."""
    return db.scalar(
        select(
            exists().where(
                LeadStage.contact_id == contact_id,
                LeadStage.stage_id == PipelineStage.id,
                PipelineStage.slug == "won",
            )
        )
    ) is True


def won_pending_map(db: Session, contact_ids: list[int]) -> dict[int, bool]:
    """
    contact id -> True when the contact's latest `won` row has no sale created after it.
    Contacts that never reached `won` are left out of the result.
    """
    if not contact_ids:
        return {}
    latest_won = (
        select(
            LeadStage.contact_id.label("contact_id"),
            func.max(LeadStage.changed_at).label("won_at"),
        )
        .join(PipelineStage, PipelineStage.id == LeadStage.stage_id)
        .where(LeadStage.contact_id.in_(contact_ids), PipelineStage.slug == "won")
        .group_by(LeadStage.contact_id)
        .subquery()
    )
    sold_after = exists().where(
        Sale.contact_id == latest_won.c.contact_id,
        Sale.created_at > latest_won.c.won_at,
    )
    rows = db.execute(select(latest_won.c.contact_id, sold_after)).all()
    return {int(contact_id): not bool(sold) for contact_id, sold in rows}
