"""
Expense API schemas — Pydantic request and response models.

Category values: petrol | food | maintenance | accommodation | other
Status values:   pending | approved | rejected
"""

import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ExpenseCategory = Literal["petrol", "food", "maintenance", "accommodation", "other"]
ExpenseStatus = Literal["pending", "approved", "rejected"]


# ── Request schemas ────────────────────────────────────────────────────────────

class ExpenseCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    category: ExpenseCategory
    amount: float = Field(gt=0)
    bill_photo_url: str | None = None


class ExpenseRejectRequest(BaseModel):
    rejection_reason: str = Field(min_length=1, max_length=500)


# ── Response schemas ───────────────────────────────────────────────────────────

class ExpenseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    employee_id: int | None
    employee_name: str | None
    title: str
    category: str
    amount: float
    bill_photo_url: str | None
    status: str
    rejection_reason: str | None
    reviewed_by: int | None
    reviewed_by_name: str | None
    reviewed_at: datetime.datetime | None
    created_at: datetime.datetime


class ExpenseListResponse(BaseModel):
    items: list[ExpenseResponse]
    total: int
    pending_count: int
