"""
TenantApiKey — API keys used to authenticate public inbound lead endpoints.

Stored in the PUBLIC schema. Only the SHA-256 hash of the raw key is stored, never
the plaintext. The raw key is shown to the admin once at creation time.
"""
import datetime
import os

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from database import Base

_PUBLIC = {} if os.getenv("DATABASE_URL", "").startswith("sqlite") else {"schema": "public"}
_TENANTS_FK = "tenants.id" if not _PUBLIC else "public.tenants.id"


class TenantApiKey(Base):
    __tablename__ = "tenant_api_keys"
    __table_args__ = _PUBLIC

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey(_TENANTS_FK))
    # SHA-256 hex digest — 64 characters, never the plaintext key.
    key_hash: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(60), default="default", server_default="default")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
