from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class BranchResponse(BaseModel):
    """
    Branch returned in contact responses and the GET /branches list.

    id   — use this when creating/updating a contact (send branch_id=1)
    code — short slug for the branch (e.g. 'malappuram')
    name — human-readable label for display (e.g. 'Malappuram')
    """
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    code: str
    is_active: bool


class BranchCreate(BaseModel):
    name: Annotated[str, Field(min_length=2, max_length=100)]


class BranchUpdate(BaseModel):
    name: Annotated[str, Field(min_length=2, max_length=100)] | None = None
    is_active: bool | None = None
