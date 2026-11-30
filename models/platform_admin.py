"""
PlatformAdmin — the Ogera owner / platform operator accounts.

Lives in the PUBLIC schema (table: platform_admins). Not an employee: a platform admin
can create companies (POST /platform/tenants) but has no place in any company's data.

Accounts are created with scripts/create_platform_admin.py, which prompts for the password.
No password is stored in code, in .env or in git.
"""
import datetime
import os
from typing import Optional

from sqlalchemy import Column, DateTime, func
from sqlmodel import SQLModel, Field

_PUBLIC_SCHEMA = {} if os.getenv("DATABASE_URL", "").startswith("sqlite") else {"schema": "public"}


class PlatformAdmin(SQLModel, table=True):
    __tablename__ = "platform_admins"
    __table_args__ = _PUBLIC_SCHEMA

    id: Optional[int] = Field(default=None, primary_key=True)
    email: str = Field(max_length=180, unique=True)
    name: str = Field(max_length=120)
    # argon2 hash, never the plain password.
    password_hash: str = Field(max_length=255)
    is_active: bool = Field(default=True)
    created_at: datetime.datetime = Field(
        sa_column=Column("created_at", DateTime, nullable=False, server_default=func.now())
    )
