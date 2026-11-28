"""
WhatsAppPendingStatus — a delivery receipt that arrived before its message was saved.

Created by scripts/migrations/006_whatsapp_and_tags.sql (section A4); keep the columns identical.
No foreign key, by design: it is matched on `wamid` once the message row appears, then deleted.
One row per wamid (wacrm keeps one per wamid and status); the furthest status is kept.
"""
import datetime

from sqlalchemy import DateTime, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class WhatsAppPendingStatus(Base):
    __tablename__ = "whatsapp_pending_statuses"

    wamid: Mapped[str] = mapped_column(String(100), primary_key=True)
    status: Mapped[str] = mapped_column(String(20))
    error_code: Mapped[str | None] = mapped_column(String(20))
    error_message: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
