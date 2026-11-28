"""
WhatsAppConversation — one chat thread per WhatsApp number, in one tenant schema.

Created by scripts/migrations/006_whatsapp_and_tags.sql (section A2); keep the columns identical.

wacrm keys a conversation by contact inside an account_id; here the tenant is the schema and the key is
the number itself (`wa_phone`, digits with country code, no '+'), linked to a lead and/or a contact.
Who may see it follows that lead's or contact's assignee (services/whatsapp_conversations.py);
`assigned_to` is kept by the table but not used.
"""
import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from database import Base

STATUSES = ("open", "pending", "closed")


class WhatsAppConversation(Base):
    __tablename__ = "whatsapp_conversations"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    wa_phone: Mapped[str] = mapped_column(String(20), unique=True)
    profile_name: Mapped[str | None] = mapped_column(String(150))
    lead_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("leads.id", ondelete="SET NULL"))
    contact_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("contacts.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(10), default="open", server_default="open")
    assigned_to: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id", ondelete="SET NULL"))
    unread_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_message_text: Mapped[str | None] = mapped_column(Text)
    last_message_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    last_inbound_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))  # 24-hour window
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        Index("idx_wa_conv_last", "last_message_at"),
        Index("idx_wa_conv_lead", "lead_id"),
        Index("idx_wa_conv_assigned", "assigned_to"),
    )
