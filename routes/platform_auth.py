"""
Platform admin sign-in.

  POST /platform/auth/login   email + password -> platform token (used as Bearer on /platform/tenants)
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr
from sqlalchemy.orm import Session

from config import PLATFORM_TOKEN_TTL_MINUTES
from database import get_public_db
from services.platform_auth import authenticate, create_platform_token

router = APIRouter(prefix="/platform/auth", tags=["platform"])


class PlatformLogin(BaseModel):
    email: EmailStr
    password: str


class PlatformLoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    name: str
    email: str


@router.post("/login", response_model=PlatformLoginResponse, summary="Platform admin sign-in")
def platform_login(body: PlatformLogin, db: Session = Depends(get_public_db)) -> PlatformLoginResponse:
    admin = authenticate(db, body.email, body.password)
    if admin is None:
        # Same message for unknown email, wrong password and inactive account.
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return PlatformLoginResponse(
        access_token=create_platform_token(admin),
        expires_in=PLATFORM_TOKEN_TTL_MINUTES * 60,
        name=admin.name,
        email=admin.email,
    )
