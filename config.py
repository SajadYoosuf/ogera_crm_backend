import os
from datetime import timedelta
from dotenv import load_dotenv

load_dotenv()

# Browser origins allowed to call the API (comma separated). Add the deployed web app's address here.
CORS_ORIGINS = [origin.strip() for origin in os.getenv("CORS_ORIGINS", "").split(",") if origin.strip()]

# JWT Configuration
SECRET_KEY = os.getenv("SECRET_KEY", "your-secret-key-change-in-production")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", str(5 * 24 * 60)))  # 5 days

# Passwords (employee passwords and reset passwords share these limits)
PASSWORD_MIN_LENGTH = int(os.getenv("PASSWORD_MIN_LENGTH", "6"))
PASSWORD_MAX_LENGTH = int(os.getenv("PASSWORD_MAX_LENGTH", "15"))

# Forgot password: the emailed code and the short-lived token that follows it
RESET_CODE_TTL_MINUTES = int(os.getenv("RESET_CODE_TTL_MINUTES", "10"))    # how long a code stays valid
RESET_TOKEN_TTL_MINUTES = int(os.getenv("RESET_TOKEN_TTL_MINUTES", "10"))  # time to set the new password after verifying

# Where uploaded files (the company logo) are stored and served from at /uploads.
# Vercel's deployed filesystem is read-only; /tmp is writable but ephemeral.
DEFAULT_UPLOAD_DIR = (
    "/tmp/ogera_uploads"
    if os.getenv("VERCEL")
    else os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")
)
UPLOAD_DIR = os.getenv("UPLOAD_DIR", DEFAULT_UPLOAD_DIR)

# Outgoing email (SMTP). Email sending is skipped, with a log line, when SMTP_HOST is unset.
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM = os.getenv("SMTP_FROM", SMTP_USER)
SMTP_FROM_NAME = os.getenv("SMTP_FROM_NAME", "Ogera CRM")
# "starttls" (port 587), "ssl" (port 465) or "none"
SMTP_SECURITY = os.getenv("SMTP_SECURITY", "starttls").lower()
APP_LOGIN_URL = os.getenv("APP_LOGIN_URL", "https://ogera-45upilrar-sajadyoosufs-projects.vercel.app")

# Lead lifecycle: days before a retry follow-up is auto-scheduled on no_answer / not_now
RETRY_FOLLOWUP_DAYS = int(os.getenv("RETRY_FOLLOWUP_DAYS", "3"))

# Hours after contact creation when the auto-scheduled first follow-up is due (staff roles only)
AUTO_FOLLOWUP_HOURS = int(os.getenv("AUTO_FOLLOWUP_HOURS", "48"))

# Notification settings
# Path to the Firebase service account key JSON file (downloaded from Firebase Console)
FIREBASE_SERVICE_ACCOUNT_JSON = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON", "")
# Contacts with no logged interaction in this many hours trigger an inactivity reminder
NOTIF_INACTIVITY_HOURS = int(os.getenv("NOTIF_INACTIVITY_HOURS", "48"))
# Hour (0–23, IST) when the daily task digest is sent
NOTIF_DIGEST_HOUR = int(os.getenv("NOTIF_DIGEST_HOUR", "8"))
# Set NOTIF_DIGEST_ENABLED=false to disable the daily digest entirely
NOTIF_DIGEST_ENABLED = os.getenv("NOTIF_DIGEST_ENABLED", "true").lower() == "true"
# Public address of this API (scheme + host, e.g. https://api.example.com; a trailing /api/v1 is fine), used for
# the WhatsApp Callback URL shown in Settings. Empty = the request's host, which behind a proxy may show http.
PUBLIC_API_URL = os.getenv("PUBLIC_API_URL", "").strip()


# ── WhatsApp: platform settings (our one Meta app) ────────────────────────────
# Each tenant's own WhatsApp credentials (phone number id, WABA id, access token) live in
# <schema>.whatsapp_config, never here. These are read on every call, not at import, so a
# changed value or a test's monkeypatch takes effect without a restart.
# The old WHATSAPP_* names are still read for one release, so a deploy that has not renamed
# them yet keeps working. Remove the fallbacks after that release.

def _env(new: str, old: str | None = None, default: str = "") -> str:
    value = os.getenv(new, "").strip()
    if not value and old:
        value = os.getenv(old, "").strip()
    return value or default


def meta_app_id() -> str:
    return _env("META_APP_ID", "WHATSAPP_APP_ID")


def meta_app_secret() -> str:
    """Signs every webhook from our Meta app. Used when the tenant has no app secret of its own."""
    return _env("META_APP_SECRET", "WHATSAPP_APP_SECRET")


def meta_webhook_verify_token() -> str:
    """Platform verify token for Meta's webhook handshake. Each tenant's saved token is accepted too."""
    return _env("META_WEBHOOK_VERIFY_TOKEN", "WHATSAPP_VERIFY_TOKEN")


def meta_api_version() -> str:
    """
    Graph API version for a new connection. A saved connection uses its own api_version.
    Meta keeps a version about two years: v21.0 ends 21 January 2027, v25.0 ends 29 July 2028
    (developers.facebook.com/documentation/development/graph-api/changelog).
    """
    return _env("META_API_VERSION", default="v25.0")  # supported until 29 July 2028


# ── Hostinger file storage for WhatsApp media (Phase 5) ───────────────────────
# Media downloaded from Meta is uploaded here so it stays accessible after Meta's
# 24-hour CDN expiry. Files land at public_html/wa-media/ and are served publicly.

def meta_es_config_id() -> str:
    """Embedded Signup v4 config id (from the Meta App Dashboard → WhatsApp → Embedded Signup)."""
    return _env("META_ES_CONFIG_ID")


def hostinger_api_key() -> str:
    return _env("HOSTINGER_API_KEY")


def hostinger_username() -> str:
    return _env("HOSTINGER_USERNAME")


def hostinger_domain() -> str:
    return _env("HOSTINGER_DOMAIN")


def hostinger_media_path() -> str:
    """Subdirectory under public_html where media files are stored."""
    return _env("HOSTINGER_MEDIA_PATH", default="wa-media")


def hostinger_media_base_url() -> str:
    """Public base URL that serves public_html content, e.g. https://media.example.com"""
    return _env("HOSTINGER_MEDIA_BASE_URL").rstrip("/")
