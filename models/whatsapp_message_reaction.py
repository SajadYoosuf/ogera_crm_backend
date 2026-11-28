"""
WhatsAppMessageReaction — an emoji on a message: at most one from the customer ('in') and one from
staff ('out') per message.

Created by scripts/migrations/006_whatsapp_and_tags.sql (section A5); keep the columns identical.
"""
import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class WhatsAppMessageReaction(Base):
    __tablename__ = "whatsapp_message_reactions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    message_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("whatsapp_messages.id", ondelete="CASCADE"))
    emoji: Mapped[str] = mapped_column(String(16))
    direction: Mapped[str] = mapped_column(String(4))        # in | out
    employee_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id", ondelete="SET NULL"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (UniqueConstraint("message_id", "direction"),)
