"""create quotation tables

Revision ID: 0001
Revises:
Create Date: 2026-12-02

Creates three tables in the target tenant schema:
  quote_sequences   — per-year counter that allocates quote_no (QT-YYYY-NNNN)
  quotations        — one row per quote (draft | sent | accepted | rejected | deleted)
  quotation_items   — product lines belonging to a quote

Equivalent raw SQL: migrations/006_quotations.sql
Run against each tenant schema:
    alembic -x schema=ventino upgrade head
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── quote_sequences ───────────────────────────────────────────────────────
    # One row per calendar year. services/quote_number.py locks this row with
    # SELECT … FOR UPDATE and increments last_seq before every quote INSERT.
    op.create_table(
        "quote_sequences",
        sa.Column("id",       sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("year",     sa.Integer(),    nullable=False),
        sa.Column("last_seq", sa.Integer(),    nullable=False, server_default="0"),
        sa.UniqueConstraint("year", name="uq_quote_sequences_year"),
        sa.CheckConstraint("last_seq >= 0", name="ck_quote_sequences_last_seq_nonneg"),
    )

    # ── quotations ────────────────────────────────────────────────────────────
    op.create_table(
        "quotations",
        sa.Column("id",             sa.BigInteger(),    primary_key=True, autoincrement=True),
        # Human-readable number e.g. QT-2026-0001. Unique per schema.
        sa.Column("quote_no",       sa.String(32),      nullable=False),
        sa.Column("contact_id",     sa.BigInteger(),    sa.ForeignKey("contacts.id"), nullable=False),
        sa.Column("lead_id",        sa.BigInteger(),    sa.ForeignKey("leads.id"),    nullable=True),
        sa.Column("created_by",     sa.BigInteger(),    sa.ForeignKey("employees.id"), nullable=False),
        sa.Column("updated_by",     sa.BigInteger(),    sa.ForeignKey("employees.id"), nullable=True),
        # Status flow: draft → sent → accepted/rejected.  'deleted' is a soft-delete of a draft.
        # 'expired' is derived at read time (status == 'sent' and valid_until < today);
        # the DB row stays 'sent'.
        sa.Column("status",         sa.String(16),      nullable=False, server_default="draft"),
        sa.Column("valid_until",    sa.Date(),          nullable=True),
        sa.Column("notes",          sa.Text(),          nullable=True),
        sa.Column("reject_reason",  sa.Text(),          nullable=True),
        sa.Column("subtotal",       sa.Numeric(12, 2),  nullable=False, server_default="0"),
        sa.Column("discount_total", sa.Numeric(12, 2),  nullable=False, server_default="0"),
        sa.Column("total_amount",   sa.Numeric(12, 2),  nullable=False, server_default="0"),
        sa.Column("sent_at",        sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at",    sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at",    sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at",     sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at",     sa.DateTime(timezone=True), nullable=True),
        # Set when an accepted quote is converted to a Sale via /convert-to-sale.
        sa.Column("sale_id",        sa.BigInteger(),    sa.ForeignKey("sales.id"), nullable=True),
        sa.UniqueConstraint("quote_no", name="uq_quotations_quote_no"),
        sa.CheckConstraint(
            "status IN ('draft', 'sent', 'accepted', 'rejected', 'expired', 'deleted')",
            name="ck_quotations_status",
        ),
        sa.CheckConstraint(
            "status <> 'rejected' OR (reject_reason IS NOT NULL AND length(trim(reject_reason)) > 0)",
            name="ck_quotations_reject_reason",
        ),
        sa.CheckConstraint("subtotal >= 0",       name="ck_quotations_subtotal_nonneg"),
        sa.CheckConstraint("discount_total >= 0", name="ck_quotations_discount_nonneg"),
        sa.CheckConstraint("total_amount >= 0",   name="ck_quotations_total_nonneg"),
    )

    op.create_index("idx_quotations_contact_id",     "quotations", ["contact_id"])
    op.create_index("idx_quotations_created_by",     "quotations", ["created_by"])
    op.create_index("idx_quotations_status",         "quotations", ["status"])
    op.create_index("idx_quotations_contact_status", "quotations", ["contact_id", "status"])

    # ── quotation_items ───────────────────────────────────────────────────────
    # Prices are snapshotted at quote creation; catalogue changes don't affect existing quotes.
    op.create_table(
        "quotation_items",
        sa.Column("id",           sa.BigInteger(),   primary_key=True, autoincrement=True),
        sa.Column("quotation_id", sa.BigInteger(),   sa.ForeignKey("quotations.id", ondelete="CASCADE"), nullable=False),
        # product_id may be NULL for free-text custom line items.
        sa.Column("product_id",   sa.BigInteger(),   sa.ForeignKey("products.id"), nullable=True),
        sa.Column("product_name", sa.String(120),    nullable=False),
        sa.Column("quantity",     sa.Numeric(12, 2), nullable=False),
        sa.Column("unit_price",   sa.Numeric(12, 2), nullable=False),
        sa.Column("discount",     sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("line_total",   sa.Numeric(12, 2), nullable=False),
        sa.Column("sort_order",   sa.Integer(),      nullable=False, server_default="0"),
        sa.CheckConstraint("quantity > 0",    name="ck_quotation_items_quantity_positive"),
        sa.CheckConstraint("unit_price >= 0", name="ck_quotation_items_unit_price_nonneg"),
        sa.CheckConstraint("discount >= 0",   name="ck_quotation_items_discount_nonneg"),
        sa.CheckConstraint("line_total >= 0", name="ck_quotation_items_line_total_nonneg"),
    )

    op.create_index("idx_quotation_items_quotation_id", "quotation_items", ["quotation_id"])


def downgrade() -> None:
    op.drop_table("quotation_items")
    op.drop_table("quotations")
    op.drop_table("quote_sequences")
