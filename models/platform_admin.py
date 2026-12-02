"""
PlatformAdmin — the Ogera owner / platform operator accounts.

Lives in the PUBLIC schema (table: platform_admins). Not an employee: a platform admin
can create companies (POST /platform/tenants) but has no place in any company's data.

Accounts are created with scripts/create_platform_admin.py, which prompts for the password.
No password is stored in code, in .env or in git.
"""
import datetime
import os

from sqlalchemy import Boolean, DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from database import Base

_PUBLIC = {} if os.getenv("DATABASE_URL", "").startswith("sqlite") else {"schema": "public"}


class PlatformAdmin(Base):
    __tablename__ = "platform_admins"
    __table_args__ = _PUBLIC

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(180), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    # argon2 hash, never the plain password.
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
