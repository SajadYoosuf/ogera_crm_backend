"""WhatsApp Phase 3: conversations, receipts, reactions, contact-only numbers and the conversation API.

Meta is never called: sends go to a fake httpx.Client. Webhook changes are applied by calling the service
directly (services/whatsapp_webhook), the same functions the route queues as background tasks.
"""
import base64
import datetime
import os
import time

import pytest
from sqlalchemy import select, update

import services.whatsapp_meta as meta
from conftest import SessionLocal
from models import LeadSource, LeadStatus, Notification, Role
from models.contact import Contact
from models.lead import Lead
from models.whatsapp_config import WhatsAppConfig
from models.whatsapp_conversation import WhatsAppConversation
from models.whatsapp_message import WhatsAppMessage
from models.whatsapp_message_reaction import WhatsAppMessageReaction
from models.whatsapp_pending_status import WhatsAppPendingStatus
from models.whatsapp_template import WhatsAppTemplate
from services.crypto import encrypt_secret
from services.whatsapp_status import can_advance, furthest_reachable
from services.whatsapp_webhook import handle_change, process_inbound_message

_PHONES = iter(f"96{n:08d}" for n in range(10_000_000, 99_999_999))


@pytest.fixture(autouse=True)
def _setup(monkeypatch, app):
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setattr("services.whatsapp_service.send_lead_welcome", lambda *a, **k: None)
    monkeypatch.setattr("services.notification_service.dispatch_notification_push", lambda *a, **k: None)
    with SessionLocal() as db:
        db.execute(update(Role).where(Role.slug.in_(["admin", "manager"])).values(see_all_records=True))
        db.execute(update(Role).where(Role.slug == "sales_executive").values(permissions={"leads": "crud"}))
        for i, (slug, name) in enumerate([("new", "New"), ("contacted", "Contacted")]):
            db.add(LeadStatus(slug=slug, name=name, sort_order=i, is_active=True))
        db.commit()


@pytest.fixture()
def fake_meta(monkeypatch):
    """Record every Graph call; each send returns the next wamid in `wamids` (default wamid.OUT<n>)."""
    class Recorder(list):
        wamids: list = []

    calls = Recorder()

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, json=None, headers=None):
            calls.append({"url": url, "json": json})

            class R:
                status_code = 200
                wamid = calls.wamids.pop(0) if calls.wamids else f"wamid.OUT{len(calls)}"

                def json(self):
                    return {"messages": [{"id": self.wamid}]}
            return R()

    monkeypatch.setattr(meta.httpx, "Client", FakeClient)
    with SessionLocal() as db:
        db.add(WhatsAppConfig(phone_number_id="105000000000001", waba_id="104000000000001", api_version="v25.0",
                              access_token_enc=encrypt_secret("EAAGtoken1234567890"), verify_token="vt", status="connected"))
        db.commit()
    return calls


# ── helpers ──────────────────────────────────────────────────────────────────

def _text(phone, wamid, text="Hi, need a quote", **extra):
    return {"from": phone, "id": wamid, "type": "text", "timestamp": str(int(time.time())), "text": {"body": text}, **extra}


def _deliver(message, profile=None):
    process_inbound_message("test", "104000000000001", message, profile)


def _lead(client, headers, assigned_to=None):
    with SessionLocal() as db:
        source_id = db.scalars(select(LeadSource.id).where(LeadSource.slug == "website")).one()
    body = {"first_name": "Asha", "phone": next(_PHONES), "source_id": source_id}
    if assigned_to is not None:
        body["assigned_to"] = assigned_to
    r = client.post("/leads?allow_duplicate=false", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def _contact(owner_id=None, name="Ravi Plumber"):
    phone = next(_PHONES)
    with SessionLocal() as db:
        row = Contact(name=name, phone=phone, phone_key=phone, contact_type="consumer", assigned_to=owner_id)
        db.add(row)
        db.commit()
        return row.id, phone


def _conv(wa_phone):
    with SessionLocal() as db:
        return db.scalar(select(WhatsAppConversation).where(WhatsAppConversation.wa_phone == wa_phone))


def _status(wamid, status, **extra):
    return {"id": wamid, "status": status, "timestamp": str(int(time.time())), "recipient_id": "x", **extra}


# ── inbound ──────────────────────────────────────────────────────────────────

def test_a_contact_only_number_is_saved_to_its_conversation_without_a_lead(client, login):
    _, admin = login("admin"); _, manager = login("manager"); _, anu = login("anu")
    contact_id, phone = _contact(owner_id=anu["id"])

    _deliver(_text("91" + phone, "wamid.C1", "Do you have 1000L tanks?"), profile="Ravi")

    with SessionLocal() as db:
        assert db.scalars(select(Lead)).all() == []
        conv = db.scalar(select(WhatsAppConversation))
        assert (conv.wa_phone, conv.contact_id, conv.lead_id, conv.unread_count, conv.profile_name) == ("91" + phone, contact_id, None, 1, "Ravi")
        msg = db.scalar(select(WhatsAppMessage))
        assert (msg.conversation_id, msg.lead_id, msg.body, msg.status) == (conv.id, None, "Do you have 1000L tanks?", "received")
        notes = db.scalars(select(Notification).where(Notification.type == "whatsapp_inbound")).all()
    assert sorted(n.recipient_id for n in notes) == sorted([admin["id"], manager["id"], anu["id"]])
    assert {(n.entity_type, n.entity_id) for n in notes} == {("contact", contact_id)}


def test_a_new_number_gets_a_lead_and_one_conversation_for_all_its_messages(client, login):
    login("admin")
    _deliver(_text("919876500101", "wamid.N1", "first"))
    _deliver(_text("919876500101", "wamid.N2", "second"))

    with SessionLocal() as db:
        lead = db.scalars(select(Lead)).one()
        conv = db.scalars(select(WhatsAppConversation)).one()
        assert (conv.lead_id, conv.unread_count, conv.last_message_text) == (lead.id, 2, "second")
        assert conv.last_inbound_at is not None and conv.status == "open"
        assert [m.conversation_id for m in db.scalars(select(WhatsAppMessage)).all()] == [conv.id, conv.id]


def test_a_thread_saved_under_another_spelling_is_reused_and_corrected(client, login):
    admin_h, _ = login("admin")
    lead = _lead(client, admin_h)
    with SessionLocal() as db:
        db.add(WhatsAppConversation(wa_phone=lead["phone"], lead_id=lead["id"], status="open", unread_count=0))
        db.commit()

    _deliver(_text("91" + lead["phone"], "wamid.S1"))

    with SessionLocal() as db:
        convs = db.scalars(select(WhatsAppConversation)).all()
    assert [(c.wa_phone, c.lead_id, c.unread_count) for c in convs] == [("91" + lead["phone"], lead["id"], 1)]


def test_a_closed_conversation_reopens_when_the_customer_writes(client, login):
    login("admin")
    _deliver(_text("919876500102", "wamid.R1"))
    with SessionLocal() as db:
        db.execute(update(WhatsAppConversation).values(status="closed"))
        db.commit()
    _deliver(_text("919876500102", "wamid.R2"))
    assert _conv("919876500102").status == "open"


@pytest.mark.parametrize("message, ctype, body, media", [
    ({"type": "image", "image": {"id": "M1", "mime_type": "image/jpeg", "caption": "this one"}}, "image", "this one", ("M1", "image/jpeg", None)),
    ({"type": "document", "document": {"id": "M2", "mime_type": "application/pdf", "filename": "quote.pdf"}}, "document", "quote.pdf", ("M2", "application/pdf", "quote.pdf")),
    ({"type": "sticker", "sticker": {"id": "M3", "mime_type": "image/webp"}}, "image", None, ("M3", "image/webp", None)),
    ({"type": "location", "location": {"latitude": 11.05, "longitude": 76.07, "name": "Shop"}}, "location", "Shop - 11.05,76.07", (None, None, None)),
    ({"type": "button", "button": {"text": "Call me", "payload": "CALL"}}, "interactive", "Call me", (None, None, None)),
    ({"type": "poll", "poll": {}}, "text", "[Unsupported message type: poll]", (None, None, None)),
])
def test_each_message_type_is_stored_with_readable_text(client, login, message, ctype, body, media):
    login("admin")
    _deliver({"from": "919876500103", "id": "wamid.T1", "timestamp": str(int(time.time())), **message})
    with SessionLocal() as db:
        msg = db.scalar(select(WhatsAppMessage))
    assert (msg.content_type, msg.body, (msg.media_id, msg.media_mime, msg.media_filename)) == (ctype, body, media)


def test_a_sender_with_no_phone_number_is_skipped(client, login):
    login("admin")
    _deliver({"from_user_id": "IN.ENT.abcd1234", "id": "wamid.U1", "type": "text", "timestamp": "1", "text": {"body": "hi"}})
    with SessionLocal() as db:
        assert db.scalars(select(WhatsAppConversation)).all() == [] and db.scalars(select(Lead)).all() == []


def test_a_reply_keeps_the_message_it_quotes(client, login, fake_meta):
    admin_h, _ = login("admin")
    _deliver(_text("919876500104", "wamid.Q1", "price?"))
    conv = _conv("919876500104")
    _deliver(_text("919876500104", "wamid.Q2", "and delivery?", context={"id": "wamid.Q1"}))

    items = client.get(f"/whatsapp/conversations/{conv.id}/messages", headers=admin_h).json()["items"]
    assert items[1]["reply_to"]["text"] == "price?" and items[0]["reply_to"] is None


def test_reactions_set_change_and_clear_the_customers_emoji(client, login, fake_meta):
    admin_h, _ = login("admin")
    _deliver(_text("919876500105", "wamid.X1"))
    conv = _conv("919876500105")
    sent = client.post(f"/whatsapp/conversations/{conv.id}/messages", headers=admin_h, json={"message": "Here you go"}).json()

    def react(emoji, target=sent["wamid"]):
        _deliver({"from": "919876500105", "id": f"wamid.R{emoji or 'x'}", "type": "reaction", "timestamp": "1",
                  "reaction": {"message_id": target, "emoji": emoji}})

    def emojis():
        with SessionLocal() as db:
            return [(r.emoji, r.direction) for r in db.scalars(select(WhatsAppMessageReaction)).all()]

    react("👍"); assert emojis() == [("👍", "in")]
    react("❤️"); assert emojis() == [("❤️", "in")]
    react("", ); assert emojis() == []
    react("👍", target="wamid.unknown"); assert emojis() == []
    assert _conv("919876500105").unread_count == 1  # reactions are not new messages


# ── receipts ─────────────────────────────────────────────────────────────────

def test_the_status_ladder_only_moves_forward():
    assert can_advance("sent", "delivered") and can_advance("delivered", "read") and can_advance("sent", "read")
    assert not can_advance("read", "delivered") and not can_advance("delivered", "failed")
    assert can_advance("sent", "failed") and not can_advance("failed", "read")
    assert furthest_reachable("sent", ["read", "delivered"]) == "read"
    assert furthest_reachable("read", ["delivered"]) is None


def test_receipts_update_the_sent_message_and_never_go_backwards(client, login, fake_meta):
    admin_h, _ = login("admin")
    _deliver(_text("919876500106", "wamid.D1"))
    conv = _conv("919876500106")
    sent = client.post(f"/whatsapp/conversations/{conv.id}/messages", headers=admin_h, json={"message": "ok"}).json()
    wamid = sent["wamid"]

    handle_change("test", "", "messages", {"statuses": [_status(wamid, "delivered"), _status(wamid, "read")]})
    handle_change("test", "", "messages", {"statuses": [_status(wamid, "delivered")]})  # late, out of order

    with SessionLocal() as db:
        msg = db.scalar(select(WhatsAppMessage).where(WhatsAppMessage.wamid == wamid))
        assert msg.status == "read" and msg.delivered_at is not None and msg.read_at is not None


def test_a_failed_send_keeps_metas_reason(client, login, fake_meta):
    admin_h, _ = login("admin")
    _deliver(_text("919876500107", "wamid.F0"))
    conv = _conv("919876500107")
    wamid = client.post(f"/whatsapp/conversations/{conv.id}/messages", headers=admin_h, json={"message": "ok"}).json()["wamid"]

    handle_change("test", "", "messages", {"statuses": [_status(wamid, "failed", errors=[{
        "code": 131047, "title": "Re-engagement message",
        "error_data": {"details": "More than 24 hours have passed since the customer last replied."}}])]})

    msg = client.get(f"/whatsapp/conversations/{conv.id}/messages", headers=admin_h).json()["items"][-1]
    assert (msg["status"], msg["error_code"]) == ("failed", "131047")
    assert msg["error_message"].startswith("More than 24 hours")


def test_a_receipt_that_arrives_first_is_applied_when_the_message_is_saved(client, login, fake_meta):
    admin_h, _ = login("admin")
    _deliver(_text("919876500108", "wamid.P0"))
    conv = _conv("919876500108")
    handle_change("test", "", "messages", {"statuses": [_status("wamid.EARLY", "delivered"), _status("wamid.EARLY", "read")]})
    with SessionLocal() as db:
        assert db.get(WhatsAppPendingStatus, "wamid.EARLY").status == "read"  # the furthest is kept

    fake_meta.wamids.append("wamid.EARLY")
    sent = client.post(f"/whatsapp/conversations/{conv.id}/messages", headers=admin_h, json={"message": "hi"}).json()

    assert sent["status"] == "read"
    with SessionLocal() as db:
        assert db.get(WhatsAppPendingStatus, "wamid.EARLY") is None


def test_template_status_webhooks_update_the_template(client, login):
    login("admin")
    with SessionLocal() as db:
        db.add(WhatsAppTemplate(name="offer", language="en_US", status="PENDING", category="MARKETING",
                                body_text="Hi", meta_template_id="777"))
        db.commit()
    handle_change("test", "104000000000001", "message_template_status_update",
                  {"event": "APPROVED", "message_template_id": 777, "message_template_name": "offer",
                   "message_template_language": "en_US"})
    with SessionLocal() as db:
        assert db.scalar(select(WhatsAppTemplate.status)) == "APPROVED"


def test_the_welcome_message_is_saved_in_the_leads_conversation(client, login, fake_meta):
    admin_h, _ = login("admin")
    with SessionLocal() as db:
        db.execute(update(WhatsAppConfig).values(welcome_template="welcome"))
        db.commit()
    lead = _lead(client, admin_h)
    assert client.post(f"/leads/{lead['id']}/send-whatsapp", headers=admin_h).status_code == 200

    with SessionLocal() as db:
        conv = db.scalars(select(WhatsAppConversation)).one()
        msg = db.scalars(select(WhatsAppMessage)).one()
    assert (conv.lead_id, conv.wa_phone) == (lead["id"], "91" + lead["phone"])
    assert (msg.direction, msg.content_type, msg.template_name, msg.conversation_id) == ("out", "template", "welcome", conv.id)


# ── conversation API ─────────────────────────────────────────────────────────

def _ids(client, headers, **params):
    return [c["id"] for c in client.get("/whatsapp/conversations", headers=headers, params=params).json()["items"]]


def test_who_sees_which_conversation(client, login):
    admin_h, _ = login("admin")
    anu_h, anu = login("anu")
    _, raj = login("raj")
    mine = _lead(client, admin_h, anu["id"])
    other = _lead(client, admin_h, raj["id"])
    contact_id, contact_phone = _contact(owner_id=anu["id"])
    _deliver(_text("91" + mine["phone"], "wamid.V1"))
    _deliver(_text("91" + other["phone"], "wamid.V2"))
    _deliver(_text("91" + contact_phone, "wamid.V3"))
    with SessionLocal() as db:
        db.add(WhatsAppConversation(wa_phone="15550001111", status="open", unread_count=0))  # linked to nobody
        db.commit()
    by_phone = {c.wa_phone: c.id for c in SessionLocal().scalars(select(WhatsAppConversation)).all()}

    assert len(_ids(client, admin_h)) == 4
    assert sorted(_ids(client, anu_h)) == sorted([by_phone["91" + mine["phone"]], by_phone["91" + contact_phone]])
    assert client.get(f"/whatsapp/conversations/{by_phone['91' + other['phone']]}", headers=anu_h).status_code == 403
    assert client.get(f"/whatsapp/conversations/{by_phone['15550001111']}", headers=anu_h).status_code == 403
    assert client.get("/whatsapp/conversations/999999", headers=admin_h).status_code == 404


def test_list_is_newest_first_with_unread_and_owner(client, login):
    admin_h, _ = login("admin")
    _, anu = login("anu")
    first = _lead(client, admin_h, anu["id"])
    _deliver(_text("91" + first["phone"], "wamid.L1", "older"))
    time.sleep(1.1)
    _deliver(_text("919876500109", "wamid.L2", "newer"))

    items = client.get("/whatsapp/conversations", headers=admin_h).json()["items"]
    assert [i["last_message_text"] for i in items] == ["newer", "older"]
    older = items[1]
    assert (older["unread_count"], older["owner_name"], older["name"], older["window_open"]) == (1, "Anu Sales", "Asha", True)


def test_status_filter_and_change(client, login):
    admin_h, _ = login("admin")
    _deliver(_text("919876500110", "wamid.ST1"))
    conv = _conv("919876500110")

    r = client.patch(f"/whatsapp/conversations/{conv.id}", headers=admin_h, json={"status": "closed"})
    assert r.status_code == 200 and r.json()["status"] == "closed"
    assert _ids(client, admin_h, status="closed") == [conv.id]
    assert _ids(client, admin_h, status="open") == []
    assert client.patch(f"/whatsapp/conversations/{conv.id}", headers=admin_h, json={"status": "archived"}).status_code == 422


def test_read_clears_unread_and_the_badge(client, login):
    admin_h, _ = login("admin")
    _deliver(_text("919876500111", "wamid.RD1")); _deliver(_text("919876500111", "wamid.RD2"))
    conv = _conv("919876500111")
    assert client.get("/whatsapp/conversations/unread-count", headers=admin_h).json() == {"count": 1}

    assert client.post(f"/whatsapp/conversations/{conv.id}/read", headers=admin_h).json() == {"ok": True}

    assert client.get("/whatsapp/conversations/unread-count", headers=admin_h).json() == {"count": 0}
    items = client.get(f"/whatsapp/conversations/{conv.id}/messages", headers=admin_h).json()["items"]
    assert all(m["is_read"] for m in items)


def test_messages_page_backwards_with_before_id(client, login):
    admin_h, _ = login("admin")
    for n in range(5):
        _deliver(_text("919876500112", f"wamid.PG{n}", f"m{n}"))
    conv = _conv("919876500112")
    page = client.get(f"/whatsapp/conversations/{conv.id}/messages", headers=admin_h, params={"limit": 2}).json()
    assert [m["body"] for m in page["items"]] == ["m3", "m4"] and page["has_more"]
    older = client.get(f"/whatsapp/conversations/{conv.id}/messages", headers=admin_h,
                       params={"limit": 2, "before_id": page["items"][0]["id"]}).json()
    assert [m["body"] for m in older["items"]] == ["m1", "m2"]


def test_updated_since_returns_only_changed_conversations(client, login):
    admin_h, _ = login("admin")
    _deliver(_text("919876500113", "wamid.US1"))
    since = client.get("/whatsapp/conversations", headers=admin_h).json()["server_time"]
    assert _ids(client, admin_h, updated_since=since) == []
    time.sleep(0.05)
    _deliver(_text("919876500113", "wamid.US2"))
    assert _ids(client, admin_h, updated_since=since) == [_conv("919876500113").id]


def test_assign_moves_the_lead_but_not_a_contact(client, login):
    admin_h, _ = login("admin")
    anu_h, anu = login("anu")
    _, raj = login("raj")
    lead = _lead(client, admin_h, raj["id"])
    _deliver(_text("91" + lead["phone"], "wamid.AS1"))
    conv = _conv("91" + lead["phone"])

    assert client.post(f"/whatsapp/conversations/{conv.id}/assign", headers=anu_h, json={"employee_id": anu["id"]}).status_code == 403
    r = client.post(f"/whatsapp/conversations/{conv.id}/assign", headers=admin_h, json={"employee_id": anu["id"]})
    assert r.status_code == 200 and r.json()["owner_id"] == anu["id"]
    assert conv.id in _ids(client, anu_h)

    _, contact_phone = _contact(owner_id=raj["id"])
    _deliver(_text("91" + contact_phone, "wamid.AS2"))
    contact_conv = _conv("91" + contact_phone)
    r = client.post(f"/whatsapp/conversations/{contact_conv.id}/assign", headers=admin_h, json={"employee_id": anu["id"]})
    assert r.status_code == 400 and "contact" in r.json()["detail"]


def test_a_contact_only_conversation_can_be_answered(client, login, fake_meta):
    admin_h, _ = login("admin")
    _, contact_phone = _contact()
    _deliver(_text("91" + contact_phone, "wamid.CR1"))
    conv = _conv("91" + contact_phone)

    r = client.post(f"/whatsapp/conversations/{conv.id}/messages", headers=admin_h, json={"message": "Yes, in stock"})

    assert r.status_code == 201, r.text
    assert (r.json()["direction"], r.json()["lead_id"], r.json()["status"]) == ("out", None, "sent")
    assert fake_meta[-1]["json"]["to"] == "91" + contact_phone
    assert _conv("91" + contact_phone).last_message_text == "Yes, in stock"


def test_conversation_routes_need_sign_in(client):
    assert client.get("/whatsapp/conversations").status_code == 401
    assert client.get("/whatsapp/conversations/unread-count").status_code == 401


def test_a_signed_webhook_is_saved_end_to_end(client, login, monkeypatch):
    """Route → signature → tenant → background task → conversation, message and receipt (no stubs)."""
    import hashlib, hmac, json
    from models.whatsapp_config import WhatsAppTenantMap
    login("admin")
    monkeypatch.setenv("META_APP_SECRET", "platform-secret")
    with SessionLocal() as db:
        db.add(WhatsAppTenantMap(waba_id="104000000000009", phone_number_id="105000000000009", schema_name="test"))
        db.commit()
    payload = {"object": "whatsapp_business_account", "entry": [{"id": "104000000000009", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "metadata": {"phone_number_id": "105000000000009"},
        "contacts": [{"profile": {"name": "Meera"}, "wa_id": "919876500199"}],
        "messages": [_text("919876500199", "wamid.E2E", "hello from Meta")],
        "statuses": [_status("wamid.NOT_YET_SAVED", "delivered")],
    }}]}]}
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(b"platform-secret", body, hashlib.sha256).hexdigest()

    r = client.post("/webhooks/whatsapp", content=body, headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig})

    assert r.status_code == 200
    conv = _conv("919876500199")
    assert (conv.profile_name, conv.last_message_text, conv.unread_count) == ("Meera", "hello from Meta", 1)
    with SessionLocal() as db:
        assert db.get(WhatsAppPendingStatus, "wamid.NOT_YET_SAVED").status == "delivered"
