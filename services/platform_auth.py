"""
Platform admin login — tokens and the dependency that guards POST /platform/tenants.

A platform token is a JWT signed with the same SECRET_KEY as employee tokens, but it carries
typ="platform" and no "tenant" claim. So:
  - an employee token is rejected by the platform routes (no typ=platform);
  - a platform token is rejected by every company route (no tenant claim).
"""
import hashlib
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from auth import verify_password
from config import ALGORITHM, PLATFORM_TOKEN_TTL_MINUTES, SECRET_KEY
from database import get_public_db
from models import PlatformAdmin

PLATFORM_TYP = "platform"
_bearer = HTTPBearer(auto_error=False)


def _fingerprint(password_hash: str) -> str:
    return hashlib.sha256(password_hash.encode()).hexdigest()[:16]


def authenticate(db: Session, email: str, password: str) -> PlatformAdmin | None:
    admin = db.query(PlatformAdmin).filter(PlatformAdmin.email == email.lower()).first()
    if admin is None or not admin.is_active:
        return None
    if not verify_password(password, admin.password_hash):
        return None
    return admin


def create_platform_token(admin: PlatformAdmin) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=PLATFORM_TOKEN_TTL_MINUTES)
    payload = {
        "sub": str(admin.id),
        "typ": PLATFORM_TYP,
        # Changing the password changes the fingerprint, so old tokens stop working.
        "phf": _fingerprint(admin.password_hash),
        "exp": expire,
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def require_platform_admin(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_public_db),
) -> PlatformAdmin:
    unauthorised = HTTPException(status_code=401, detail="Platform sign-in required", headers={"WWW-Authenticate": "Bearer"})
    if creds is None:
        raise unauthorised
    try:
        payload = jwt.decode(creds.credentials, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        raise unauthorised
    if payload.get("typ") != PLATFORM_TYP:
        raise unauthorised
    try:
        admin = db.get(PlatformAdmin, int(payload["sub"]))
    except (KeyError, ValueError):
        raise unauthorised
    if admin is None or not admin.is_active or payload.get("phf") != _fingerprint(admin.password_hash):
        raise unauthorised
    return admin
