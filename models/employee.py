"""
Employee database model.

Multi-tenant note:
  No schema in __table_args__. The table resolves to whichever schema
  the connection's search_path is set to (e.g. SET search_path TO ventino).
  database.get_session_for_schema() sets that before every query.

role_id is an integer FK to roles.id. At login, get_current_user() also loads the
Role row and attaches employee._role_slug as a transient attribute for permission checks.
"""
import datetime
from typing import TYPE_CHECKING, List

from sqlalchemy import BigInteger, DateTime, ForeignKey, SmallInteger, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base

if TYPE_CHECKING:
    from .contact import Contact
    from .lead_stage import LeadStage


class Employee(Base):
    __tablename__ = "employees"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(180), unique=True)

    # Never expose this in API responses. Always stored hashed (argon2).
    password_hash: Mapped[str] = mapped_column(String(255))

    # Integer FK to roles.id. Use employee._role_slug (set by get_current_user)
    # for permission checks — it holds the role's slug string.
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id"))

    phone: Mapped[str | None] = mapped_column(String(20), nullable=True, unique=True)

    is_active: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="1")

    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    # Soft delete: NULL = employee is active. Non-NULL = deleted timestamp.
    deleted_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

    # Latest FCM push token (web or mobile). Notification dispatch also reads fcm_devices.
    fcm_token: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # FK to branches table (ventino schema).
    branch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("branches.id"), nullable=True
    )

    # --- Relationships (Python only — no extra columns) ---

    assigned_contacts: Mapped[List["Contact"]] = relationship(
        "Contact",
        back_populates="assigned_employee",
        foreign_keys="[Contact.assigned_to]",
    )

    created_contacts: Mapped[List["Contact"]] = relationship(
        "Contact",
        back_populates="creator",
        foreign_keys="[Contact.created_by]",
    )

    lead_stage_changes: Mapped[List["LeadStage"]] = relationship(
        "LeadStage",
        back_populates="changed_by_employee",
    )

    # branch_id FK is defined above. The Branch relationship is NOT declared here
    # because we can't annotate the type without a circular import; query Branch directly.
