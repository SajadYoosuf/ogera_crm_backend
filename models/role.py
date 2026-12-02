"""
Role model.

No schema in __table_args__ — lives in whichever schema the connection's
search_path is set to (e.g. ventino.roles).

Columns:
  slug      — machine-readable key (unique); used for permission checks in code.
  name      — human-readable label (unique).
  is_active — 0 = hidden from the "assign role" dropdown; employees keep their role.
  parent_id, is_system, description, see_all_records, permissions — added by
            scripts/migrations/002_roles_permissions.sql.
"""
import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, JSON, SmallInteger, String, func
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)

    # Machine-readable key used in permission checks. e.g. "admin", "manager".
    slug: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    is_active: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="1")

    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("roles.id", ondelete="SET NULL"), nullable=True
    )
    is_system: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Heads (admin/manager) see every record; everyone else sees only what is assigned to them.
    see_all_records: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    permissions: Mapped[dict] = mapped_column(JSON, nullable=False, server_default="{}")

    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
