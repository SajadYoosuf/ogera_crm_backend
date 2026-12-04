import logging
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from config import CORS_ORIGINS, UPLOAD_DIR
from routes import auth_router, password_reset_router, contacts_router, contact_interactions_router, recent_activity_router, employees_router, lead_sources_router, notifications_router, pipeline_router, roles_router, settings_router, diagnostics_router, leads_router, lead_inbound_router, webhooks_router, api_keys_router, branches_router, contact_fields_router, products_router, product_field_definitions_router, contact_products_router, lead_interactions_router, lead_statuses_router, lead_whatsapp_router, lead_tasks_router, followup_settings_router, whatsapp_inbox_router, whatsapp_config_router, whatsapp_templates_router, dashboard_router, analytics_router
from routes.platform_tenants import router as platform_tenants_router
from routes.platform_auth import router as platform_auth_router
from middleware import RequestLoggingMiddleware
from firebase_init import init_firebase
from scheduler import start_scheduler, stop_scheduler

# Configure Python's logging so that logger.info() / logger.warning() calls
# actually appear in the PyCharm console (and any terminal).
# Without this, Python silently drops all log calls because there is no handler.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  [%(name)s]  %(message)s",
    datefmt="%H:%M:%S",
)

# Quieten noisy third-party loggers so your own messages stand out.
logging.getLogger("passlib").setLevel(logging.WARNING)
logging.getLogger("jose").setLevel(logging.WARNING)
logging.getLogger("apscheduler").setLevel(logging.WARNING)
logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize runtime services without performing database DDL or seeding."""
    logger.info("FastAPI is starting up...")

    init_firebase()
    start_scheduler()

    yield

    stop_scheduler()
    logger.info("FastAPI is shutting down...")


app = FastAPI(title="Ogera CRM API", version="1.0.0", lifespan=lifespan)


def _friendly_validation_message(error: dict) -> str:
    """
    Convert a single Pydantic validation error into a plain-English sentence.

    Pydantic error types use technical language ("String should have at least 1
    character"). This function maps those to messages a user can act on
    ("Name is required" or "Name must be at least 1 character long").

    How it works:
      - `loc`  is a tuple like ("body", "email") — we extract the field name.
      - `type` is a dotted code like "string_too_short" or "value_error" — used
               to pick the right template.
      - `ctx`  holds constraint values like {"min_length": 1, "max_length": 120}.
    """
    # Extract the user-facing field name from the loc tuple.
    # loc is e.g. ("body", "current_password") — skip wrapper keys.
    loc = error.get("loc", ())
    field_parts = [p for p in loc if p not in ("body", "query", "path", "header")]
    field = str(field_parts[-1]).replace("_", " ").capitalize() if field_parts else ""

    error_type = error.get("type", "")
    ctx = error.get("ctx", {})

    # Map technical Pydantic error types to human messages.
    if error_type in ("missing", "value_error.missing"):
        msg = "is required"
    elif error_type == "string_too_short":
        min_len = ctx.get("min_length", 1)
        msg = "is required" if min_len <= 1 else f"must be at least {min_len} characters long"
    elif error_type == "string_too_long":
        max_len = ctx.get("max_length", "")
        msg = f"must be {max_len} characters or fewer" if max_len else "is too long"
    elif error_type in ("value_error.email", "string_type") and "email" in field.lower():
        msg = "must be a valid email address"
    elif error_type == "int_parsing":
        msg = "must be a whole number"
    elif error_type == "float_parsing":
        msg = "must be a number"
    elif error_type == "bool_parsing":
        msg = "must be true or false"
    elif error_type == "enum":
        allowed = ctx.get("expected", "")
        msg = f"must be one of: {allowed}" if allowed else "is not a valid option"
    elif error_type == "string_pattern_mismatch":
        # Pattern errors are always from fields with a specific expected format.
        # Give a plain-English hint based on the field name rather than exposing the regex.
        if "code" in field.lower():
            msg = "must be exactly 6 digits"
        elif "phone" in field.lower():
            msg = "must be 7–15 digits (e.g. 9876543210)"
        else:
            msg = "is not in the expected format"
    elif error_type == "greater_than":
        msg = f"must be greater than {ctx.get('gt', '')}"
    elif error_type == "greater_than_equal":
        msg = f"must be {ctx.get('ge', '')} or more"
    elif error_type == "less_than":
        msg = f"must be less than {ctx.get('lt', '')}"
    elif error_type == "less_than_equal":
        msg = f"must be {ctx.get('le', '')} or less"
    elif error_type == "value_error":
        raw = error.get("msg", "is invalid").removeprefix("Value error, ")
        # EmailStr (and email_validator) raises value_error with a long technical
        # message like "value is not a valid email address: An email address must
        # have an @-sign." — replace the whole thing with one clean sentence.
        if "not a valid email" in raw or "email address" in raw.lower():
            msg = "must be a valid email address"
        else:
            # Other value_error messages come from our own field_validator functions
            # and are already written in plain English — pass them through as-is.
            msg = raw
            return msg if not field else f"{field} {msg}"
    else:
        # Fallback: clean up the raw Pydantic message slightly.
        msg = error.get("msg", "is invalid")

    return f"{field} {msg}".strip() if field else msg


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """
    Normalize Pydantic 422 validation errors into the same {"detail": "string"} shape
    used by every other error in the app.

    Without this, FastAPI returns {"detail": [{"type":..., "loc":..., "msg":...}]},
    a list that the frontend would have to parse differently from all other errors.

    Reports only the first validation error — showing one clear problem at a time
    is more actionable for a mobile or web form than a list of every failure.
    """
    errors = exc.errors()
    if not errors:
        return JSONResponse(status_code=422, content={"detail": "Invalid request"})

    detail = _friendly_validation_message(errors[0])
    return JSONResponse(status_code=422, content={"detail": detail})


@app.exception_handler(OperationalError)
async def db_operational_error_handler(request: Request, exc: OperationalError):
    """
    Catch SQLAlchemy OperationalError globally (DB down, connection reset, timeout).

    Without this, FastAPI returns a 500 with the raw SQLAlchemy traceback, which
    exposes connection strings, table names, and internal DB details to the client.

    Returns 503 Service Unavailable so the frontend can show "please try again"
    instead of a generic "something went wrong" and so load balancers can route
    away from unhealthy instances.
    """
    logger.error("Database operational error: %s", exc)
    return JSONResponse(
        status_code=503,
        content={"detail": "Database unavailable, please retry in a moment"},
    )


@app.exception_handler(IntegrityError)
async def db_integrity_error_handler(request: Request, exc: IntegrityError):
    """
    A write broke a database rule (unique value taken, a row still linked elsewhere, a missing
    foreign key). Return 409 with a plain message. The raw SQL error is logged, not returned.
    """
    logger.warning("Integrity error on %s %s: %s", request.method, request.url.path, exc.orig)
    return JSONResponse(
        status_code=409,
        content={"detail": "This change conflicts with existing data. Check for duplicates or linked records."},
    )


@app.exception_handler(SQLAlchemyError)
async def db_error_handler(request: Request, exc: SQLAlchemyError):
    """
    Any other database failure that no route handled (a commit that failed, a bad query).
    Logged with the traceback, answered with a generic 503. Nothing from SQL reaches the client.
    """
    logger.exception("Unhandled database error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=503,
        content={"detail": "Database error, please retry in a moment."},
    )


app.add_middleware(RequestLoggingMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# The WhatsApp webhook stays at its root path, because its URL is registered in Meta's console.
# app.include_router(webhooks_router)

# All other API routers are mounted only under /api/v1, so the docs list each endpoint once.
import routes as _route_modules  # noqa: E402

for _router_name in _route_modules.__all__:
    # if _router_name == "webhooks_router":
    #     continue
    app.include_router(getattr(_route_modules, _router_name), prefix="/api/v1")


@app.get("/api/v1/health", summary="API v1 health check", tags=["system"])
def health_check_v1():
    return {"status": "healthy", "api_version": "v1"}

Path(UPLOAD_DIR).mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")


@app.get("/", summary="API status", description="Confirms the API is running. No sign-in needed.")
def root():
    return {"message": "Ogera CRM API is running"}


@app.get("/health", summary="Health check", description="Returns healthy when the server is up. Used by uptime checks. No sign-in needed.")
def health_check():
    return {"status": "healthy"}
