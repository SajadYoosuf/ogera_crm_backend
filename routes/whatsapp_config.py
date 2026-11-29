"""
WhatsApp connection settings router (Settings → WhatsApp Connection).

  GET    /whatsapp/config                      — saved settings (secrets masked), status, webhook URL
  PUT    /whatsapp/config                      — save the credentials
  POST   /whatsapp/config/test                 — ask Meta whether the credentials work
  POST   /whatsapp/config/subscribe            — subscribe the Meta app to this WABA's webhook events
  POST   /whatsapp/config/rotate-verify-token  — generate a new webhook verify token
  DELETE /whatsapp/config                      — disconnect and delete the stored credentials

Access: the role's "whatsapp_settings" permission (Settings → Team → role permissions):
r to view, u to save, test, subscribe and rotate the verify token, d to disconnect.
Admin and manager have crud (migration 006). It is separate from "integrations" (API keys).
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from auth import get_tenant_db
from config import PUBLIC_API_URL
from models.employee import Employee
from services.permissions import require_permission
from schemas.whatsapp_config import WhatsAppConfigResponse, WhatsAppConfigUpdate, WhatsAppTestResult, EmbeddedSignupRequest
from services import whatsapp_config_service as svc

router = APIRouter(prefix="/whatsapp/config", tags=["whatsapp-config"])


def _webhook_url(request: Request) -> str:
    """
    The Callback URL to paste into Meta. The path comes from the app's own routing, so it always
    carries the /api/v1 prefix the webhook is mounted under. PUBLIC_API_URL may be given with or
    without that prefix.
    """
    path = str(request.app.url_path_for("receive_whatsapp_webhook"))  # /api/v1/webhooks/whatsapp
    base = (PUBLIC_API_URL or str(request.base_url)).rstrip("/")
    prefix = path[: -len("/webhooks/whatsapp")]  # /api/v1
    if prefix and base.endswith(prefix):
        base = base[: -len(prefix)]
    return f"{base}{path}"


@router.get("", response_model=WhatsAppConfigResponse, summary="Get WhatsApp connection settings")
def get_config(request: Request, db: Session = Depends(get_tenant_db), _: Employee = Depends(require_permission("whatsapp_settings", "r"))):
    return svc.to_response(svc.get_config(db), _webhook_url(request))


@router.put("", response_model=WhatsAppConfigResponse, summary="Save WhatsApp connection settings")
def save_config(
    body: WhatsAppConfigUpdate,
    request: Request,
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(require_permission("whatsapp_settings", "u")),
):
    cfg = svc.save_config(db, current_user._tenant_schema, body, current_user.id)
    return svc.to_response(cfg, _webhook_url(request))


@router.post("/test", response_model=WhatsAppTestResult, summary="Test the WhatsApp connection")
def test_config(request: Request, db: Session = Depends(get_tenant_db), _: Employee = Depends(require_permission("whatsapp_settings", "u"))):
    ok, detail, cfg = svc.test_connection(db)
    return WhatsAppTestResult(ok=ok, status=cfg.status, detail=detail, config=svc.to_response(cfg, _webhook_url(request)))


@router.post("/subscribe", summary="Subscribe the app to this WhatsApp Business Account")
def subscribe(db: Session = Depends(get_tenant_db), _: Employee = Depends(require_permission("whatsapp_settings", "u"))):
    ok, detail = svc.subscribe_app(db)
    if not ok:
        raise HTTPException(status_code=502, detail=detail)
    return {"ok": True, "detail": detail}


@router.post("/rotate-verify-token", response_model=WhatsAppConfigResponse, summary="Generate a new verify token")
def rotate_verify_token(request: Request, db: Session = Depends(get_tenant_db), _: Employee = Depends(require_permission("whatsapp_settings", "u"))):
    return svc.to_response(svc.rotate_verify_token(db), _webhook_url(request))


@router.post("/embedded-signup", response_model=WhatsAppConfigResponse, summary="Connect via Meta Embedded Signup v4")
def embedded_signup(
    body: EmbeddedSignupRequest,
    request: Request,
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(require_permission("whatsapp_settings", "u")),
):
    cfg = svc.embedded_signup_connect(db, current_user._tenant_schema, body.code, current_user.id)
    return svc.to_response(cfg, _webhook_url(request))


@router.delete("", status_code=204, summary="Disconnect WhatsApp and delete the stored credentials")
def delete_config(
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(require_permission("whatsapp_settings", "d")),
):
    svc.delete_config(db, current_user._tenant_schema)
