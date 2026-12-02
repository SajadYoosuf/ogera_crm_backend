"""
Ticket API schemas — Pydantic request and response models for the support tickets module.

Status values:   open | in_progress | pending | resolved | closed
Priority values: low | medium | high | urgent
"""

import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TicketStatus = Literal["open", "in_progress", "pending", "resolved", "closed"]
TicketPriority = Literal["low", "medium", "high", "urgent"]


# ── Request schemas ────────────────────────────────────────────────────────────

class TicketCreate(BaseModel):
    subject: str = Field(min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=10000)
    priority: TicketPriority = "medium"
    category: str | None = Field(default=None, max_length=100)
    contact_id: int | None = None
    assignee_id: int | None = None


class TicketUpdate(BaseModel):
    subject: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=10000)
    status: TicketStatus | None = None
    priority: TicketPriority | None = None
    category: str | None = Field(default=None, max_length=100)


class TicketAssignRequest(BaseModel):
    assignee_id: int | None = None


class TicketCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=10000)
    is_internal: bool = False


# ── Response schemas ──────────────────────────────────────────────────────────

class ContactSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str | None = None
    phone: str | None = None


class EmployeeSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str | None = None


class TicketResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_number: str
    subject: str
    description: str | None
    status: str
    priority: str
    category: str | None
    contact_id: int | None
    assigned_to: int | None
    created_by: int | None
    sla_breached: bool
    resolved_at: datetime.datetime | None
    created_at: datetime.datetime
    updated_at: datetime.datetime

    # Denormalized display helpers
    contact_name: str | None = None
    contact_phone: str | None = None
    assignee_name: str | None = None
    creator_name: str | None = None

    # Age in seconds since created_at (computed on the route layer)
    age_seconds: int | None = None


class TicketListResponse(BaseModel):
    items: list[TicketResponse]
    total: int
    skip: int
    limit: int


class TicketCommentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: int
    author_id: int | None
    body: str
    is_internal: bool
    created_at: datetime.datetime
    author_name: str | None = None


class TicketStatsResponse(BaseModel):
    open: int
    in_progress: int
    pending: int
    resolved: int
    closed: int
    overdue: int
