"""create expenses table

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04

Creates the expense claim table in the target tenant schema:
  expenses — one row per claim (pending | approved | rejected), submitted by
             an employee and reviewed by a manager or admin.

Uses IF NOT EXISTS so tenants where migrations/010_expenses.sql already ran
are left untouched. Equivalent raw SQL: migrations/010_expenses.sql
Run against each tenant schema:
    alembic -x schema=ventino upgrade head
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS expenses (
            id               BIGSERIAL PRIMARY KEY,
            employee_id      BIGINT REFERENCES employees(id) ON DELETE SET NULL,
            title            VARCHAR(500)  NOT NULL,
            category         VARCHAR(50)   NOT NULL,
            amount           NUMERIC(12,2) NOT NULL CHECK (amount >= 0),
            bill_photo_url   TEXT,
            status           VARCHAR(20)   NOT NULL DEFAULT 'pending'
                                 CHECK (status IN ('pending', 'approved', 'rejected')),
            rejection_reason TEXT,
            reviewed_by      BIGINT REFERENCES employees(id) ON DELETE SET NULL,
            reviewed_at      TIMESTAMPTZ,
            created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_expenses_employee ON expenses(employee_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_expenses_status   ON expenses(status)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_expenses_created  ON expenses(created_at)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS expenses")
