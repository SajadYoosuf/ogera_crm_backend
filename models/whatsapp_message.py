"""
WhatsAppMessage — every WhatsApp message in or out, in one tenant schema.

The table is created by SQL, not create_all: the original setup script, then
scripts/migrations/006_whatsapp_and_tags.sql (section A3), which made `lead_id` optional and added the
conversation link, template link, media, reply reference, error details and delivery times.
Keep the columns here identical to the table.

STATUS
  direction 'in':  'received' until staff open the conversation, then 'read'.
  direction 'out': 'sent' → 'delivered' → 'read', or 'failed' (only from 'sent'). Set by Meta's
                   status webhooks; see services/whatsapp_status.py for the ordering rule.
"""
import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class WhatsAppMessage(Base):
    __tablename__ = "whatsapp_messages"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    lead_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("leads.id", ondelete="CASCADE"))
    direction: Mapped[str] = mapped_column(String(4))          # 'in' | 'out'
    wamid: Mapped[str | None] = mapped_column(String(100))     # Meta message id
    content_type: Mapped[str] = mapped_column(String(20))      # text | template | image | video | audio | document | location | interactive
    body: Mapped[str | None] = mapped_column(Text)
    template_name: Mapped[str | None] = mapped_column(String(100))
    sent_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default="sent")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Added by migration 006 (A3)
    is_read: Mapped[bool | None] = mapped_column(Boolean)      # exists in ventino only; unused
    template_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("whatsapp_templates.id", ondelete="SET NULL"))
    template_params: Mapped[list | dict | None] = mapped_column(JSONB)
    conversation_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("whatsapp_conversations.id", ondelete="CASCADE")
    )
    media_id: Mapped[str | None] = mapped_column(String(100))        # Meta media id
    media_path: Mapped[str | None] = mapped_column(Text)              # our stored copy (Phase 5)
    media_mime: Mapped[str | None] = mapped_column(String(100))
    media_filename: Mapped[str | None] = mapped_column(String(255))
    reply_to_wamid: Mapped[str | None] = mapped_column(String(100))   # the message this one quotes
    error_code: Mapped[str | None] = mapped_column(String(20))
    error_message: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("idx_wa_lead", "lead_id"),
        Index("idx_wa_msg_conv", "conversation_id", "created_at"),
        Index(
            "uq_wa_msg_wamid", "wamid", unique=True,
            postgresql_where=text("wamid IS NOT NULL"), sqlite_where=text("wamid IS NOT NULL"),
        ),
    )
