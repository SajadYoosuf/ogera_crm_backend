"""
WhatsApp connection settings.

WhatsAppConfig lives in each tenant schema and holds that tenant's Meta credentials.
The access token and app secret are stored encrypted (see services/crypto.py).

WhatsAppTenantMap lives in the public schema. An inbound webhook has no login, so it
uses the WABA id from Meta's payload to find the tenant schema.

The tables are created by SQL, not create_all: whatsapp_config by the original setup script and
scripts/migrations/006_whatsapp_and_tags.sql (section A1 adds the connection and welcome columns).
Keep the columns here identical to the table.
"""
import datetime
import os

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from config import meta_api_version
from database import Base

# SQLite (used by tests) does not support named schemas.
_PUBLIC = {} if os.getenv("DATABASE_URL", "").startswith("sqlite") else {"schema": "public"}


class WhatsAppConfig(Base):
    __tablename__ = "whatsapp_config"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    phone_number_id: Mapped[str] = mapped_column(String(50))
    waba_id: Mapped[str] = mapped_column(String(50))
    app_id: Mapped[str | None] = mapped_column(String(50))
    business_id: Mapped[str | None] = mapped_column(String(50))
    api_version: Mapped[str] = mapped_column(String(10), default=meta_api_version)
    access_token_enc: Mapped[str] = mapped_column(Text)
    app_secret_enc: Mapped[str | None] = mapped_column(Text)
    verify_token: Mapped[str] = mapped_column(String(100))
    display_phone_number: Mapped[str | None] = mapped_column(String(30))
    verified_name: Mapped[str | None] = mapped_column(String(100))
    quality_rating: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(15), default="disconnected")
    connected_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    last_checked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    # Added by migration 006 (A1)
    connection_mode: Mapped[str] = mapped_column(String(10), default="manual", server_default="manual")  # manual | embedded
    registered_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    subscribed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    # Welcome template sent to a new lead. Empty welcome_template = no welcome message.
    welcome_template: Mapped[str | None] = mapped_column(String(100))
    welcome_language: Mapped[str | None] = mapped_column(String(10), default="en_US", server_default="en_US")
    welcome_header_url: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id", ondelete="SET NULL"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class WhatsAppTenantMap(Base):
    __tablename__ = "whatsapp_tenant_map"
    __table_args__ = _PUBLIC

    waba_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    phone_number_id: Mapped[str | None] = mapped_column(String(50), unique=True)
    schema_name: Mapped[str] = mapped_column(String(63))
