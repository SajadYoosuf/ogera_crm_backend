"""
Platform admin — create a new tenant (company).

  GET  /platform/tenants   HTML page: platform sign-in, then the create-company form
  POST /platform/tenants   creates the company and its first admin

POST needs  Authorization: Bearer <platform token>  from POST /platform/auth/login.
Employees of a company cannot use it: their tokens are not platform tokens.
"""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse

from models import PlatformAdmin
from schemas.platform_tenant import TenantCreate, TenantCreatedResponse
from services.platform_auth import require_platform_admin
from services.tenant_provisioning import TenantConflict, create_tenant

router = APIRouter(prefix="/platform/tenants", tags=["platform"])

PAGE_PATH = Path(__file__).resolve().parent.parent / "platform_pages" / "tenant_create.html"


@router.get("", response_class=HTMLResponse, include_in_schema=False)
def tenant_create_page() -> HTMLResponse:
    return HTMLResponse(
        PAGE_PATH.read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-store"},
    )


@router.post(
    "",
    response_model=TenantCreatedResponse,
    status_code=201,
    summary="Create a tenant (company) with its first admin",
    description="Needs a platform sign-in (Bearer token from /platform/auth/login). Creates the company's schema, default roles and options, and the owner as admin.",
)
def create_tenant_endpoint(
    body: TenantCreate,
    platform_admin: PlatformAdmin = Depends(require_platform_admin),
) -> TenantCreatedResponse:
    try:
        created = create_tenant(body)
    except TenantConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return TenantCreatedResponse(
        **created,
        message=f"Company '{created['name']}' created. The owner can sign in with their email and password.",
    )
