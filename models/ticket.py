"""
Ticket models — maps to the five support-ticket tables in each tenant schema.

Tables:
  tickets               — the core ticket record (status, priority, SLA breach flag)
  ticket_comments       — agent notes and logged customer replies
  ticket_assignments    — assignment history; current assignee = latest row
  ticket_status_history — audit trail used for SLA elapsed-time calculation
  sla_policies          — per-priority response/resolution targets (seeded by migration 006)
"""

import datetime
from sqlalchemy import BigInteger, Boolean, DateTime, FetchedValue, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_number: Mapped[str] = mapped_column(String(20), nullable=False, server_default=FetchedValue())
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="open")
    priority: Mapped[str] = mapped_column(String(20), nullable=False, default="medium")
    category: Mapped[str | None] = mapped_column(String(100))

    contact_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("contacts.id", ondelete="SET NULL"))
    assigned_to: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id", ondelete="SET NULL"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id", ondelete="SET NULL"))

    sla_breached: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    resolved_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships — load on access, not on every list query
    contact: Mapped["Contact | None"] = relationship("Contact", foreign_keys=[contact_id], lazy="select")
    assignee: Mapped["Employee | None"] = relationship("Employee", foreign_keys=[assigned_to], lazy="select")
    creator: Mapped["Employee | None"] = relationship("Employee", foreign_keys=[created_by], lazy="select")

    comments: Mapped[list["TicketComment"]] = relationship("TicketComment", back_populates="ticket", lazy="select")
    status_history: Mapped[list["TicketStatusHistory"]] = relationship("TicketStatusHistory", back_populates="ticket", lazy="select")

    __table_args__ = (
        Index("idx_tickets_status",   "status"),
        Index("idx_tickets_priority", "priority"),
        Index("idx_tickets_assigned", "assigned_to"),
        Index("idx_tickets_contact",  "contact_id"),
        Index("idx_tickets_created",  "created_at"),
    )


class TicketComment(Base):
    __tablename__ = "ticket_comments"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False)
    author_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id", ondelete="SET NULL"))
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_internal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    ticket: Mapped["Ticket"] = relationship("Ticket", back_populates="comments")
    author: Mapped["Employee | None"] = relationship("Employee", foreign_keys=[author_id], lazy="select")

    __table_args__ = (
        Index("idx_ticket_comments_ticket", "ticket_id"),
    )


class TicketAssignment(Base):
    __tablename__ = "ticket_assignments"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False)
    assignee_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id", ondelete="SET NULL"))
    assigned_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id", ondelete="SET NULL"))
    assigned_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("idx_ticket_assignments_ticket", "ticket_id"),
    )


class TicketStatusHistory(Base):
    __tablename__ = "ticket_status_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(30))
    to_status: Mapped[str] = mapped_column(String(30), nullable=False)
    changed_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("employees.id", ondelete="SET NULL"))
    changed_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    ticket: Mapped["Ticket"] = relationship("Ticket", back_populates="status_history")

    __table_args__ = (
        Index("idx_ticket_status_history_ticket", "ticket_id"),
    )


class SLAPolicy(Base):
    __tablename__ = "sla_policies"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    priority: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    first_response_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    resolution_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=24)
