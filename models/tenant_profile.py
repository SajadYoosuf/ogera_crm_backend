"""
TenantProfile — company details that belong to the platform, not to one tenant schema.

Lives in the PUBLIC schema, one row per tenant (tenant_id is the primary key).
Holds the business category chosen when the tenant was created (e.g. "Water tanks").
"""
import datetime
import os

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from database import Base

_PUBLIC = {} if os.getenv("DATABASE_URL", "").startswith("sqlite") else {"schema": "public"}
_TENANTS_FK = "tenants.id" if not _PUBLIC else "public.tenants.id"


class TenantProfile(Base):
    __tablename__ = "tenant_profiles"
    __table_args__ = _PUBLIC

    tenant_id: Mapped[int] = mapped_column(ForeignKey(_TENANTS_FK), primary_key=True)
    category: Mapped[str] = mapped_column(String(60))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
