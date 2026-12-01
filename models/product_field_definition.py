"""
ProductFieldDefinition model — admin-editable field definitions for product data.

WHAT IS THIS?
    Describes the extra attributes a product can carry in its JSONB `products.data` bag:
    the key (field_name), the label shown in the UI, the type and dropdown options.
    Same idea as ContactFieldDefinition, but for products.

MULTI-TENANT:
    Lives in each tenant's PostgreSQL schema.
"""

import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class ProductFieldDefinition(Base):
    __tablename__ = "product_field_definitions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # Key in products.data (e.g. 'capacity_litres'). Unique within a tenant.
    field_name: Mapped[str] = mapped_column(String(50), unique=True)
    field_label: Mapped[str] = mapped_column(String(100))
    # 'text' | 'dropdown' | 'number' | 'boolean'
    field_type: Mapped[str] = mapped_column(String(20))
    # Non-null only for field_type='dropdown'. Example: ["plastic", "steel"]
    options: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    is_required: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    show_in_list: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
