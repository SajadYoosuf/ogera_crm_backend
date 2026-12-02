"""
JWT helpers, password hashing, and FastAPI auth dependencies.

Each JWT contains three claims:
  sub    — employee ID
  tenant — PostgreSQL schema name (e.g. "ventino")
  phf    — first 16 hex chars of SHA-256(password_hash)
           If the employee changes their password, phf changes and
           the old token is rejected on the next request.
"""
import hashlib
import logging
from datetime import datetime, timedelta
from typing import Optional

from jose import JWTError, jwt
from passlib.context import CryptContext
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBearer
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from config import SECRET_KEY, ALGORITHM, ACCESS_TOKEN_EXPIRE_MINUTES
from database import get_session_for_schema, _validate_schema_name
from models import Employee, Role

logger = logging.getLogger(__name__)

pwd_context = CryptContext(schemes=["argon2"], deprecated="auto")

# auto_error=False so we can return 401 instead of FastAPI's default 403.
security = HTTPBearer(auto_error=False)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)


def _password_fingerprint(password_hash: str) -> str:
    return hashlib.sha256(password_hash.encode()).hexdigest()[:16]


def create_access_token(
    employee_id: int,
    password_hash: str,
    tenant_schema: str,
    expires_delta: Optional[timedelta] = None,
) -> str:
    _validate_schema_name(tenant_schema)
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    payload = {
        "sub": str(employee_id),
        "exp": expire,
        "phf": _password_fingerprint(password_hash),
        "tenant": tenant_schema,
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def get_current_user(request: Request, credentials=Depends(security)) -> Employee:
    """
    FastAPI dependency — decode JWT and return the authenticated employee.

    Raises 401 if the token is missing, invalid, or the password changed.
    Raises 403 if the account is deactivated.
    Raises 503 if the database is unavailable.
    """
    if credentials is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Please sign in again.")

    try:
        payload = jwt.decode(credentials.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        employee_id_raw = payload.get("sub")
        tenant_schema = payload.get("tenant")
        token_phf = payload.get("phf")

        if employee_id_raw is None:
            raise ValueError("Missing sub claim")
        employee_id = int(employee_id_raw)
    except (JWTError, TypeError, ValueError) as exc:
        logger.warning("TOKEN REJECTED — decode error: %s", exc)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Please sign in again.")

    if not tenant_schema:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Please sign in again.")

    try:
        _validate_schema_name(tenant_schema)
    except ValueError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Please sign in again.")

    try:
        with get_session_for_schema(tenant_schema) as db:
            # One round trip for the employee and their role (LEFT OUTER JOIN keeps employees with no role)
            row = db.execute(
                select(Employee, Role.slug, Role.permissions, Role.see_all_records)
                .outerjoin(Role, Role.id == Employee.role_id)
                .where(Employee.id == employee_id)
            ).first()
            employee = row[0] if row else None
            role_slug: Optional[str] = row[1] if row else None
            role_permissions: dict = dict(row[2] or {}) if row and row[2] else {}
            role_see_all = bool(row[3]) if row and row[3] is not None else False
    except OperationalError as exc:
        logger.error("TOKEN — DB error: %s", exc)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Server unavailable, please retry in a moment.")

    if employee is None or employee.deleted_at is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Please sign in again.")

    if not employee.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            detail="Your account has been deactivated. Please contact your administrator.")

    current_phf = _password_fingerprint(employee.password_hash)
    if not token_phf or token_phf != current_phf:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            detail="Your session has expired. Please sign in again.")

    # Attach transient attributes. object.__setattr__ is used because SQLModel
    # raises ValueError when you set an attribute that is not a declared field.
    object.__setattr__(employee, "_tenant_schema", tenant_schema)
    object.__setattr__(employee, "_role_slug", role_slug)
    # Head-style visibility comes from the role row (roles.see_all_records); admin always sees all.
    object.__setattr__(employee, "_see_all", role_see_all or role_slug == "admin")
    # services/permissions.can() reads this: {"integrations": "ru", ...} from the role row.
    object.__setattr__(employee, "_permissions", role_permissions)
    object.__setattr__(employee, "role_slug", role_slug)
    # Read by middleware.py so every request log shows who made it and their role.
    request.state.actor_name = employee.name
    request.state.actor_role = role_slug

    return employee


def get_tenant_db(current_user: Employee = Depends(get_current_user)):
    """
    FastAPI dependency — yields a DB Session scoped to the authenticated employee's tenant schema.

    Usage in a route:
        db: Session = Depends(get_tenant_db)

    How it works:
        1. get_current_user (above) decodes the JWT, reads tenant from the "tenant" claim
           (e.g. "ventino"), and attaches _tenant_schema to the returned Employee object.
        2. This dependency opens a connection and runs SET search_path TO ventino so every
           SQL query in the request automatically hits ventino.contacts, ventino.branches, etc.

    Why not get_db():
        get_db() opens a plain session with NO search_path override — it queries the DB
        user's default schema (usually public), which does NOT have contacts or branches.
    """
    with get_session_for_schema(current_user._tenant_schema) as db:
        yield db


# Roles that can manage employees, settings, and other admin tasks.
HEAD_OFFICE_ROLES = ("admin", "manager")


def require_roles(*roles):
    """
    Returns a FastAPI dependency that allows only employees with the given role slugs.

    Usage:
        Depends(require_roles("admin", "manager"))
    """
    allowed = {r.value if hasattr(r, "value") else r for r in roles}

    def checker(current_user: Employee = Depends(get_current_user)) -> Employee:
        role_slug = getattr(current_user, "_role_slug", None)
        if not current_user.is_active or role_slug not in allowed:
            needed = " or ".join(sorted(allowed))
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                detail=f"Your role ({role_slug or 'unknown'}) is not allowed to do this. "
                                       f"Only {needed} can. Ask an admin or manager.")
        return current_user

    return checker


require_admin_or_manager = require_roles(*HEAD_OFFICE_ROLES)
