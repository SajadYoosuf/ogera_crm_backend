"""
TenantProfile — company details that belong to the platform, not to one tenant schema.

Lives in the PUBLIC schema, one row per tenant (`tenant_id` is the primary key).
Holds the business category chosen when the tenant was created (e.g. "Water tanks").

Kept in its own table, not as a column on public.tenants, so that adding it does not
change the row shape that the login and tenant lookups already read.
"""
import datetime
import os
from typing import Optional

from sqlalchemy import Column, DateTime, func
from sqlmodel import SQLModel, Field

_PUBLIC_SCHEMA = {} if os.getenv("DATABASE_URL", "").startswith("sqlite") else {"schema": "public"}


class TenantProfile(SQLModel, table=True):
    __tablename__ = "tenant_profiles"
    __table_args__ = _PUBLIC_SCHEMA

    # SQLite (tests) creates `tenants` without the "public" schema, so the FK target must match.
    tenant_id: Optional[int] = Field(
        default=None,
        primary_key=True,
        foreign_key="tenants.id" if not _PUBLIC_SCHEMA else "public.tenants.id",
    )
    category: str = Field(max_length=60)
    created_at: datetime.datetime = Field(
        sa_column=Column("created_at", DateTime, nullable=False, server_default=func.now())
    )
