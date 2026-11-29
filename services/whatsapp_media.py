"""
WhatsApp media caching: download from Meta's CDN, store on Hostinger public_html.

Called eagerly on webhook receipt after the message row is committed. All errors
are swallowed so a Hostinger outage never drops an inbound message. When caching
fails, `media_path` stays null and the proxy endpoint (`GET /{conv}/messages/{id}/media`)
serves as a fallback for authenticated staff, re-fetching from Meta on demand.

TUS 1.0.0 upload flow (Hostinger):
  1. POST {upload_url}/{relative_path}?override=true
     Headers: X-Auth, X-Auth-Rest, Tus-Resumable: 1.0.0,
              Upload-Length: <bytes>, Upload-Offset: 0
     → 201 Created
  2. PATCH {upload_url}/{relative_path}?override=true
     Headers: X-Auth, X-Auth-Rest, Tus-Resumable: 1.0.0,
              Content-Type: application/offset+octet-stream, Upload-Offset: 0
     + body bytes → 204 No Content
"""
import logging
import mimetypes
import re
from dataclasses import dataclass

import httpx
from sqlalchemy.orm import Session

import config
from models.whatsapp_message import WhatsAppMessage
from services.whatsapp_config_service import WhatsAppCredentials

logger = logging.getLogger(__name__)

DOWNLOAD_TIMEOUT = 30.0
UPLOAD_TIMEOUT = 60.0
_SAFE = re.compile(r"[^A-Za-z0-9._-]")


def _ext(mime: str | None) -> str:
    if not mime:
        return ".bin"
    ext = mimetypes.guess_extension(mime.split(";")[0].strip(), strict=False)
    return ext or ".bin"


def _safe_name(media_id: str, mime: str | None) -> str:
    base = _SAFE.sub("_", media_id)[:80]
    return f"{base}{_ext(mime)}"


@dataclass
class _UploadCreds:
    url: str
    auth_key: str
    rest_auth_key: str


def _get_upload_creds() -> _UploadCreds:
    api_key = config.hostinger_api_key()
    username = config.hostinger_username()
    domain = config.hostinger_domain()
    if not api_key or not username or not domain:
        raise ValueError("HOSTINGER_API_KEY, HOSTINGER_USERNAME and HOSTINGER_DOMAIN must be set")

    endpoint = f"https://developers.hostinger.com/api/hosting/v1/websites/{username}/{domain}/files/upload-url"
    with httpx.Client(timeout=15.0) as client:
        resp = client.get(endpoint, headers={"Authorization": f"Bearer {api_key}"})
    if resp.status_code != 200:
        raise RuntimeError(f"Hostinger upload-url: HTTP {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    return _UploadCreds(url=data["url"], auth_key=data["auth_key"], rest_auth_key=data["rest_auth_key"])


def _download_media(media_id: str, creds: WhatsAppCredentials) -> bytes:
    # Step 1: resolve the CDN URL.
    meta_url = f"{creds.base_url}/{media_id}"
    with httpx.Client(timeout=DOWNLOAD_TIMEOUT) as client:
        r = client.get(meta_url, headers={"Authorization": f"Bearer {creds.access_token}"})
    if r.status_code != 200:
        raise RuntimeError(f"Meta media URL resolve: HTTP {r.status_code}")
    cdn_url = r.json().get("url")
    if not cdn_url:
        raise RuntimeError("Meta media URL missing in response")

    # Step 2: download the bytes.
    with httpx.Client(timeout=DOWNLOAD_TIMEOUT, follow_redirects=True) as client:
        r = client.get(cdn_url, headers={"Authorization": f"Bearer {creds.access_token}"})
    if r.status_code != 200:
        raise RuntimeError(f"Meta CDN download: HTTP {r.status_code}")
    return r.content


def _upload_to_hostinger(data: bytes, relative_path: str, upload_creds: _UploadCreds) -> None:
    headers = {"X-Auth": upload_creds.auth_key, "X-Auth-Rest": upload_creds.rest_auth_key, "Tus-Resumable": "1.0.0"}
    url = f"{upload_creds.url.rstrip('/')}/{relative_path}?override=true"
    with httpx.Client(timeout=UPLOAD_TIMEOUT) as client:
        # Create the upload slot.
        r = client.post(url, headers={**headers, "Upload-Length": str(len(data)), "Upload-Offset": "0"})
        if r.status_code not in (200, 201):
            raise RuntimeError(f"Hostinger TUS create: HTTP {r.status_code}: {r.text[:200]}")
        # Upload the bytes.
        r = client.patch(url, content=data, headers={
            **headers,
            "Content-Type": "application/offset+octet-stream",
            "Upload-Offset": "0",
        })
    if r.status_code not in (200, 204):
        raise RuntimeError(f"Hostinger TUS upload: HTTP {r.status_code}: {r.text[:200]}")


def cache_media(db: Session, msg: WhatsAppMessage, wa_creds: WhatsAppCredentials) -> None:
    """
    Download `msg.media_id` from Meta and store it on Hostinger. Updates
    `msg.media_path` and flushes (the caller must commit). Swallows all
    errors — a failed cache leaves media_path null for the proxy to handle.
    """
    if not msg.media_id:
        return
    if msg.media_path:
        return  # already cached

    try:
        filename = _safe_name(msg.media_id, msg.media_mime)
        media_folder = config.hostinger_media_path()
        relative_path = f"{media_folder}/{filename}"

        data = _download_media(msg.media_id, wa_creds)
        upload_creds = _get_upload_creds()
        _upload_to_hostinger(data, relative_path, upload_creds)

        base_url = config.hostinger_media_base_url()
        if base_url:
            msg.media_path = f"{base_url}/{relative_path}"
        else:
            domain = config.hostinger_domain()
            msg.media_path = f"https://{domain}/{relative_path}"
        db.flush()
        logger.info("Cached WhatsApp media %s → %s", msg.media_id, msg.media_path)
    except Exception:
        logger.warning("Failed to cache WhatsApp media %s (message %s)", msg.media_id, msg.id, exc_info=True)
