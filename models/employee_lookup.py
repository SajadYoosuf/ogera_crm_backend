"""
EmployeeLookup — lives in the public schema (table: employee_tenant_map).

First stop at login: given an email address it tells us which PostgreSQL schema
holds that employee's data. The schema name is then read from public.tenants.
"""
from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class EmployeeLookup(Base):
    __tablename__ = "employee_tenant_map"
    __table_args__ = {"schema": "public"}

    email: Mapped[str] = mapped_column(String(180), primary_key=True)
    # FK to public.tenants.id is enforced by the database; not declared here so
    # SQLite-based tests (which have no "public" schema) can create this table.
    tenant_id: Mapped[int] = mapped_column(Integer)
