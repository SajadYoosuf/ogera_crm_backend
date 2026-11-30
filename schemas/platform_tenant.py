"""
Platform tenant API schemas — Pydantic.

  TenantCreate           request body for POST /platform/tenants
  TenantCreatedResponse  response (201) — never echoes the owner's password
"""
from typing import Annotated, Optional

from pydantic import BaseModel, EmailStr, Field, field_validator

from .employee import _validate_password, _validate_phone


class TenantCreate(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    category: Annotated[str, Field(min_length=2, max_length=60)]
    owner_name: Annotated[str, Field(min_length=1, max_length=120)]
    owner_email: EmailStr
    owner_password: str
    # Optional. Stored as the last 10 digits, the same as employee phones.
    owner_phone: Optional[Annotated[str, Field(max_length=20)]] = None

    @field_validator("name", "category", "owner_name", mode="after")
    @classmethod
    def strip_and_require(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v

    @field_validator("owner_email", mode="after")
    @classmethod
    def lower_email(cls, v: str) -> str:
        return v.lower()

    @field_validator("owner_password", mode="after")
    @classmethod
    def check_password(cls, v: str) -> str:
        return _validate_password(v)

    @field_validator("owner_phone", mode="after")
    @classmethod
    def check_phone(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        return _validate_phone(v.strip())


class TenantCreatedResponse(BaseModel):
    tenant_id: int
    name: str
    category: str
    schema_name: str
    owner_name: str
    owner_email: str
    owner_phone: Optional[str] = None
    message: str
