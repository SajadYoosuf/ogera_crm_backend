"""WhatsApp Phase 1: every Meta call uses the tenant's own connection, and the webhook is always signed.

Meta is never called for real: httpx.Client in services.whatsapp_meta is replaced with a fake that records
each request. Rules checked here:
  - the welcome message, the lead "WhatsApp" button and inbox replies use <schema>.whatsapp_config
    (phone number id, token, api version, welcome template), never .env
  - no welcome template saved = no welcome message
  - the webhook rejects (401) a missing or wrong signature, and a request when no secret is configured
  - the tenant's own app secret is used when saved, otherwise META_APP_SECRET
  - events are routed by phone number id, then WABA id; unknown numbers are dropped
  - the verify handshake accepts the platform token or a tenant's saved token
"""
import base64
import hashlib
import hmac
import json
import os

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import ProgrammingError

import services.whatsapp_meta as meta
from conftest import SessionLocal
from models import LeadSource, LeadStatus, Role
from models.lead import Lead
from models.whatsapp_config import WhatsAppConfig, WhatsAppTenantMap
from models.whatsapp_template import WhatsAppTemplate
from services.crypto import encrypt_secret
from services.whatsapp_config_service import get_config

PHONE_ID = "105000000000001"
WABA_ID = "104000000000001"
TOKEN = "EAAGtenanttoken1234567890abcd"
OWN_SECRET = "tenant-own-app-secret"
PLATFORM_SECRET = "platform-app-secret"
TENANT_VERIFY = "tenant-verify-token-123"
PLATFORM_VERIFY = "platform-verify-token-456"

_PHONES = iter(f"97{n:08d}" for n in range(10_000_000, 99_999_999))


@pytest.fixture(autouse=True)
def _env(monkeypatch, app):
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setattr("services.notification_service.dispatch_notification_push", lambda *a, **k: None)
    with SessionLocal() as db:
        db.execute(update(Role).where(Role.slug.in_(["admin", "manager"])).values(see_all_records=True))
        for i, (slug, name) in enumerate([("new", "New"), ("contacted", "Contacted")]):
            db.add(LeadStatus(slug=slug, name=name, sort_order=i, is_active=True))
        db.commit()


def _connect(own_secret: str | None = OWN_SECRET, welcome: str | None = None, header: str | None = None):
    """Save a WhatsApp connection for the test tenant, as Settings would."""
    with SessionLocal() as db:
        db.add(WhatsAppConfig(
            phone_number_id=PHONE_ID, waba_id=WABA_ID, api_version="v21.0",
            access_token_enc=encrypt_secret(TOKEN),
            app_secret_enc=encrypt_secret(own_secret) if own_secret else None,
            verify_token=TENANT_VERIFY, status="connected",
            welcome_template=welcome, welcome_language="ml", welcome_header_url=header,
        ))
        db.add(WhatsAppTenantMap(waba_id=WABA_ID, phone_number_id=PHONE_ID, schema_name="test"))
        db.commit()


class _FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


@pytest.fixture()
def fake_meta(monkeypatch):
    """Record every Graph call. Set fake_meta.reply = (status, payload) to change Meta's answer."""
    class Recorder(list):
        reply = (200, {"messages": [{"id": "wamid.OUT1"}]})

    calls = Recorder()

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, json=None, headers=None):
            calls.append({"url": url, "json": json, "auth": (headers or {}).get("Authorization")})
            return _FakeResponse(*calls.reply)

    monkeypatch.setattr(meta.httpx, "Client", FakeClient)
    return calls


def _new_lead(client, headers):
    with SessionLocal() as db:
        source_id = db.scalars(select(LeadSource.id).where(LeadSource.slug == "website")).one()
    r = client.post("/leads?allow_duplicate=false", json={"first_name": "Asha", "phone": next(_PHONES), "source_id": source_id}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


# ── Welcome message ──────────────────────────────────────────────────────────

def test_new_lead_gets_the_tenants_welcome_template_with_its_credentials(client, login, fake_meta):
    _connect(welcome="welcome", header="https://cdn.example.com/w.jpg")
    admin_h, _ = login("admin")

    lead = _new_lead(client, admin_h)

    assert len(fake_meta) == 1
    call = fake_meta[0]
    assert call["url"] == f"https://graph.facebook.com/v21.0/{PHONE_ID}/messages"
    assert call["auth"] == f"Bearer {TOKEN}"
    assert call["json"]["to"] == "91" + lead["phone"][-10:]
    assert call["json"]["template"] == {
        "name": "welcome", "language": {"code": "ml"},
        "components": [{"type": "header", "parameters": [{"type": "image", "image": {"link": "https://cdn.example.com/w.jpg"}}]}],
    }
    with SessionLocal() as db:
        assert db.get(Lead, lead["id"]).whatsapp_sent is True


def test_no_welcome_template_means_no_message(client, login, fake_meta):
    _connect(welcome=None)
    admin_h, _ = login("admin")
    lead = _new_lead(client, admin_h)
    assert fake_meta == []
    with SessionLocal() as db:
        assert not db.get(Lead, lead["id"]).whatsapp_sent


def test_whatsapp_button_says_why_nothing_was_sent(client, login, fake_meta):
    admin_h, _ = login("admin")
    lead = _new_lead(client, admin_h)

    r = client.post(f"/leads/{lead['id']}/send-whatsapp", headers=admin_h)
    assert r.status_code == 400 and "not connected" in r.json()["detail"]

    _connect(welcome=None)
    r = client.post(f"/leads/{lead['id']}/send-whatsapp", headers=admin_h)
    assert r.status_code == 400 and "welcome template" in r.json()["detail"]
    assert fake_meta == []


def test_whatsapp_button_sends_and_reports_a_meta_refusal(client, login, fake_meta):
    _connect(welcome=None)
    admin_h, _ = login("admin")
    lead = _new_lead(client, admin_h)  # no welcome yet: template not set
    with SessionLocal() as db:
        db.execute(update(WhatsAppConfig).values(welcome_template="welcome"))
        db.commit()

    fake_meta.reply = (400, {"error": {"message": "Template name does not exist", "code": 132001}})
    r = client.post(f"/leads/{lead['id']}/send-whatsapp", headers=admin_h)
    assert r.status_code == 502 and "Template name does not exist" in r.json()["detail"]

    fake_meta.reply = (200, {"messages": [{"id": "wamid.OK"}]})
    r = client.post(f"/leads/{lead['id']}/send-whatsapp", headers=admin_h)
    assert r.status_code == 200 and r.json() == {"success": True}
    with SessionLocal() as db:
        assert db.get(Lead, lead["id"]).whatsapp_sent is True


# ── Inbox reply ──────────────────────────────────────────────────────────────

def test_reply_uses_tenant_credentials_and_a_whatsapp_number(client, login, fake_meta):
    _connect()
    admin_h, _ = login("admin")
    lead = _new_lead(client, admin_h)

    r = client.post(f"/leads/{lead['id']}/whatsapp-reply", headers=admin_h, json={"message": "Hello"})

    assert r.status_code == 201, r.text
    assert r.json()["wamid"] == "wamid.OUT1"
    call = fake_meta[-1]
    assert call["auth"] == f"Bearer {TOKEN}" and PHONE_ID in call["url"]
    assert call["json"] == {
        "messaging_product": "whatsapp", "recipient_type": "individual",
        "to": "91" + lead["phone"][-10:], "type": "text", "text": {"body": "Hello"},
    }


def test_template_reply_uses_the_saved_templates_language(client, login, fake_meta):
    _connect()
    with SessionLocal() as db:
        db.add(WhatsAppTemplate(name="offer", language="ml", status="APPROVED", category="MARKETING", body_text="Hi {{1}}"))
        db.commit()
    admin_h, _ = login("admin")
    lead = _new_lead(client, admin_h)

    r = client.post(f"/leads/{lead['id']}/whatsapp-reply", headers=admin_h, json={"template_name": "offer", "template_params": ["Asha"]})

    assert r.status_code == 201, r.text
    assert fake_meta[-1]["json"]["template"] == {
        "name": "offer", "language": {"code": "ml"},
        "components": [{"type": "body", "parameters": [{"type": "text", "text": "Asha"}]}],
    }


def test_meta_error_text_is_kept():
    resp = _FakeResponse(400, {"error": {"message": "Bad", "code": 131047, "error_subcode": 2494010,
                                         "fbtrace_id": "Axyz", "error_data": {"details": "Outside 24h"}}})
    err = meta.read_meta_error(resp, "fallback")
    assert (err.message, err.code, err.subcode, err.fbtrace_id, err.details) == ("Bad", 131047, 2494010, "Axyz", "Outside 24h")
    assert meta.read_meta_error(_FakeResponse(500, None), "fallback").message == "fallback"


def test_a_username_sender_is_addressed_by_its_user_id():
    assert meta.recipient_fields("IN.ENT.abcd1234") == {"recipient": "IN.ENT.abcd1234"}
    assert meta.recipient_fields("919876543210") == {"recipient_type": "individual", "to": "919876543210"}


def test_a_schema_without_migration_006_counts_as_not_connected():
    class Broken:
        rolled_back = False

        def scalar(self, *a, **k):
            raise ProgrammingError("SELECT", {}, Exception("column whatsapp_config.connection_mode does not exist"))

        def rollback(self):
            self.rolled_back = True

    db = Broken()
    assert get_config(db) is None and db.rolled_back


# ── Webhook: signature and routing ───────────────────────────────────────────

def _payload(phone_number_id=PHONE_ID, waba_id=WABA_ID, wamid="wamid.IN1"):
    return {"object": "whatsapp_business_account", "entry": [{"id": waba_id, "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp",
        "metadata": {"display_phone_number": "919000000000", "phone_number_id": phone_number_id},
        "contacts": [{"profile": {"name": "Asha"}, "wa_id": "919876500077"}],
        "messages": [{"from": "919876500077", "id": wamid, "timestamp": "1", "type": "text", "text": {"body": "Hi"}}],
    }}]}]}


def _sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


@pytest.fixture()
def queued(monkeypatch):
    """What the webhook hands to the background task, instead of running it."""
    seen = []

    def record(schema, waba_id, field, value):
        for m in value.get("messages") or []:
            seen.append((m.get("from"), m.get("id"), schema))

    monkeypatch.setattr("routes.webhooks.handle_change", record)
    return seen


def _post(client, payload, secret=None, signature=None, raw: bytes | None = None):
    body = raw if raw is not None else json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    sig = signature if signature is not None else (_sign(body, secret) if secret else None)
    if sig:
        headers["X-Hub-Signature-256"] = sig
    return client.post("/webhooks/whatsapp", content=body, headers=headers)


def test_signed_with_the_tenants_own_secret_is_accepted(client, queued, monkeypatch):
    monkeypatch.setenv("META_APP_SECRET", PLATFORM_SECRET)
    _connect(own_secret=OWN_SECRET)
    r = _post(client, _payload(), secret=OWN_SECRET)
    assert r.status_code == 200
    assert queued == [("919876500077", "wamid.IN1", "test")]


def test_a_tenant_with_its_own_secret_rejects_the_platform_signature(client, queued, monkeypatch):
    monkeypatch.setenv("META_APP_SECRET", PLATFORM_SECRET)
    _connect(own_secret=OWN_SECRET)
    assert _post(client, _payload(), secret=PLATFORM_SECRET).status_code == 401
    assert queued == []


def test_a_tenant_without_its_own_secret_uses_the_platform_secret(client, queued, monkeypatch):
    monkeypatch.setenv("META_APP_SECRET", PLATFORM_SECRET)
    _connect(own_secret=None)
    assert _post(client, _payload(), secret=PLATFORM_SECRET).status_code == 200
    assert len(queued) == 1


def test_the_old_env_name_still_works_for_one_release(client, queued, monkeypatch):
    monkeypatch.setenv("WHATSAPP_APP_SECRET", PLATFORM_SECRET)
    _connect(own_secret=None)
    assert _post(client, _payload(), secret=PLATFORM_SECRET).status_code == 200


def test_missing_or_wrong_signature_is_rejected(client, queued):
    _connect()
    assert _post(client, _payload()).status_code == 401
    assert _post(client, _payload(), signature="sha256=" + "0" * 64).status_code == 401
    assert _post(client, _payload(), signature="md5=abc").status_code == 401
    assert queued == []


def test_no_secret_anywhere_rejects_instead_of_skipping(client, queued):
    _connect(own_secret=None)  # and META_APP_SECRET is blank in tests
    assert _post(client, _payload(), signature="sha256=" + "0" * 64).status_code == 401
    assert _post(client, _payload()).status_code == 401
    assert queued == []


def test_routes_by_phone_number_id_even_when_the_waba_id_differs(client, queued):
    _connect()
    assert _post(client, _payload(waba_id="999"), secret=OWN_SECRET).status_code == 200
    assert queued and queued[0][2] == "test"


def test_unknown_number_is_dropped_and_still_needs_a_signature(client, queued, monkeypatch):
    monkeypatch.setenv("META_APP_SECRET", PLATFORM_SECRET)
    unknown = _payload(phone_number_id="555", waba_id="666")
    assert _post(client, unknown).status_code == 401
    assert _post(client, unknown, secret=PLATFORM_SECRET).status_code == 200
    assert queued == []


def test_oversized_or_non_json_bodies(client, queued, monkeypatch):
    monkeypatch.setenv("META_APP_SECRET", PLATFORM_SECRET)
    big = b"x" * (4 * 1024 * 1024 + 1)
    assert _post(client, None, raw=big, secret=PLATFORM_SECRET).status_code == 413
    assert _post(client, None, raw=b"not json", secret=PLATFORM_SECRET).status_code == 400
    assert _post(client, None, raw=b"not json").status_code == 401


# ── Webhook: verify handshake ────────────────────────────────────────────────

def _verify(client, token, challenge="12345", mode="subscribe"):
    return client.get("/webhooks/whatsapp", params={"hub.mode": mode, "hub.verify_token": token, "hub.challenge": challenge})


def test_verify_accepts_the_platform_token(client, monkeypatch):
    monkeypatch.setenv("META_WEBHOOK_VERIFY_TOKEN", PLATFORM_VERIFY)
    r = _verify(client, PLATFORM_VERIFY)
    assert r.status_code == 200 and r.text == "12345"


def test_verify_accepts_the_token_shown_in_settings(client):
    _connect()
    r = _verify(client, TENANT_VERIFY)
    assert r.status_code == 200 and r.text == "12345"


def test_verify_rejects_a_wrong_token_or_missing_parameters(client, monkeypatch):
    monkeypatch.setenv("META_WEBHOOK_VERIFY_TOKEN", PLATFORM_VERIFY)
    _connect()
    assert _verify(client, "wrong").status_code == 403
    assert _verify(client, "").status_code == 400
    assert _verify(client, PLATFORM_VERIFY, mode="unsubscribe").status_code == 400


# ── Phase 2: access ──────────────────────────────────────────────────────────

def test_staff_cannot_send_the_welcome_to_a_lead_they_do_not_work(client, login, fake_meta):
    _connect(welcome="welcome")
    admin_h, _ = login("admin")
    _, raj = login("raj")
    anu_h, _ = login("anu")
    with SessionLocal() as db:
        source_id = db.scalars(select(LeadSource.id).where(LeadSource.slug == "website")).one()
    r = client.post("/leads?allow_duplicate=false", headers=admin_h,
                    json={"first_name": "Asha", "phone": next(_PHONES), "source_id": source_id, "assigned_to": raj["id"]})
    assert r.status_code == 201, r.text
    sent_before = len(fake_meta)  # the automatic welcome on create

    assert client.post(f"/leads/{r.json()['id']}/send-whatsapp", headers=anu_h).status_code == 403
    assert len(fake_meta) == sent_before
