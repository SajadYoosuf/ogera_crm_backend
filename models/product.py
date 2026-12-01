"""
Product model — the tenant's product catalogue (Phase 5).

WHAT IS THIS?
    A product a tenant sells: name, list price, optional offer price, optional SKU.
    Extra tenant-specific attributes (e.g. capacity, material) are stored in the JSONB
    `data` bag and described by ProductFieldDefinition rows.

RULES (enforced in services/product_service.py, not in the database):
    - offer_price, when set, must be <= price.
    - data keys are checked against product_field_definitions.

MULTI-TENANT:
    Lives in each tenant's PostgreSQL schema. The table is created by
    migrations/003_products_module.sql (idempotent) for existing tenants.
"""

import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        Index("idx_products_is_active_name", "is_active", "name"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120))
    # Numeric(12, 2): money is never a float.
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    offer_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    sku: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Tenant-specific attributes, validated against product_field_definitions.
    data: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id"), nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id"), nullable=True)
