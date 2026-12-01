"""
Contact creation and linking rules.

Covers:
  - GPS (lat/lng) required from mobile for field_visit source, forbidden for all others
  - Partner profile optional at creation
  - Interested products work for both consumer and partner (one product per contact)
  - Completed stage creates a linked sale, once
  - Referral tracking (referred_by_id)

Contacts have no verified / unverified status. Lead-to-contact conversion handles that flow.
"""

MOBILE = {"X-Client-Type": "mobile"}


def _make(client, headers, source_id, **overrides):
    body = {
        "contact_type": "consumer",
        "name": "Arun Kumar",
        "phone": "9600000000",
        "district": "Calicut",
        "address": "MG Road",
        "lead_source_id": source_id,
        "consumer_profile": {"house_stage": "ready"},
    }
    body.update(overrides)
    return client.post("/api/v1/contacts", json=body, headers=headers)


# ── Partner profile ───────────────────────────────────────────────────────────

def test_partner_can_be_created_without_profile(client, login, lead_source_id):
    """partner_profile is optional at creation."""
    headers, _ = login("admin")
    r = _make(client, headers, lead_source_id("meta"), phone="9600000040",
              contact_type="partner", consumer_profile=None)
    assert r.status_code == 201, r.text
    assert r.json()["partner_profile"] is None


# ── GPS / field_visit source ──────────────────────────────────────────────────

def test_field_visit_mobile_requires_gps_on_create(client, login, lead_source_id):
    """Mobile + field_visit source → latitude and longitude are required."""
    headers, _ = login("admin")
    r = _make(client, {**headers, **MOBILE}, lead_source_id("field_visit"),
              phone="9600000060", latitude=None, longitude=None)
    assert r.status_code == 400
    assert "latitude and longitude" in r.json()["detail"]


def test_field_visit_mobile_with_gps_succeeds(client, login, lead_source_id):
    """Mobile + field_visit source + lat/lng → 201."""
    headers, _ = login("admin")
    r = _make(client, {**headers, **MOBILE}, lead_source_id("field_visit"),
              phone="9600000061", latitude=11.2588, longitude=75.7804)
    assert r.status_code == 201, r.text
    assert r.json()["latitude"] == 11.2588
    assert r.json()["longitude"] == 75.7804


def test_field_visit_web_does_not_require_gps(client, login, lead_source_id):
    """Web (no X-Client-Type header) can create a field_visit contact without GPS."""
    headers, _ = login("admin")
    r = _make(client, headers, lead_source_id("field_visit"), phone="9600000062")
    assert r.status_code == 201, r.text


def test_non_field_visit_source_rejects_gps(client, login, lead_source_id):
    """GPS coordinates are only allowed for field_visit source."""
    headers, _ = login("admin")
    r = _make(client, headers, lead_source_id("meta"),
              phone="9600000063", latitude=11.2588, longitude=75.7804)
    assert r.status_code == 400
    assert "field visit" in r.json()["detail"].lower()


# ── Interested products ────────────────────────────────────────────────────────

_product_counter = 0

def _product_id(client, headers):
    """Create a product and return its id. Products require a unique slug."""
    global _product_counter
    _product_counter += 1
    r = client.post("/api/v1/products",
                    json={"name": f"Tank {_product_counter}", "slug": f"tank-{_product_counter}"},
                    headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_consumer_can_link_interested_products(client, login, lead_source_id):
    headers, _ = login("admin")
    pid = _product_id(client, headers)
    contact = _make(client, headers, lead_source_id("meta"), phone="9600000070",
                    interested_product_ids=[pid]).json()
    assert len(contact["interested_products"]) == 1
    assert contact["interested_products"][0]["id"] == pid


def test_partner_can_link_interested_products(client, login, lead_source_id):
    """Partners can also link products — e.g. products they recommend or purchase."""
    headers, _ = login("admin")
    pid = _product_id(client, headers)
    contact = _make(client, headers, lead_source_id("meta"), phone="9600000071",
                    contact_type="partner", consumer_profile=None,
                    partner_profile={"profession_type": "plumber", "work_area": "Calicut"},
                    interested_product_ids=[pid]).json()
    assert len(contact["interested_products"]) == 1
    assert contact["interested_products"][0]["id"] == pid


def test_invalid_product_id_is_rejected(client, login, lead_source_id):
    headers, _ = login("admin")
    r = _make(client, headers, lead_source_id("meta"), phone="9600000072",
              interested_product_ids=[99999])
    assert r.status_code == 400
    assert "product" in r.json()["detail"].lower()


def test_products_can_be_replaced_on_update(client, login, lead_source_id):
    headers, _ = login("admin")
    pid1 = _product_id(client, headers)
    pid2 = _product_id(client, headers)
    contact = _make(client, headers, lead_source_id("meta"), phone="9600000073",
                    interested_product_ids=[pid1]).json()
    updated = client.put(f"/api/v1/contacts/{contact['id']}",
                         json={"interested_product_ids": [pid2]},
                         headers=headers).json()
    ids = [p["id"] for p in updated["interested_products"]]
    assert pid2 in ids
    assert pid1 not in ids


def test_sending_empty_product_list_clears_products(client, login, lead_source_id):
    headers, _ = login("admin")
    pid = _product_id(client, headers)
    contact = _make(client, headers, lead_source_id("meta"), phone="9600000074",
                    interested_product_ids=[pid]).json()
    assert len(contact["interested_products"]) == 1

    updated = client.put(f"/api/v1/contacts/{contact['id']}",
                         json={"interested_product_ids": []},
                         headers=headers).json()
    assert updated["interested_products"] == []


def test_completed_stage_creates_linked_sale_without_house_stage(client, login, lead_source_id, stage_id_for):
    headers, employee = login("admin")
    pid = _product_id(client, headers)
    contact = _make(client, headers, lead_source_id("meta"), phone="9600000075",
                    consumer_profile=None, interested_product_ids=[pid]).json()

    response = client.post(
        f"/api/v1/contacts/{contact['id']}/stages",
        json={"stage_id": stage_id_for("won", "consumer"), "changed_by": employee["id"]},
        headers=headers,
    )
    assert response.status_code == 201, response.text

    sales = client.get("/api/v1/sales", headers=headers).json()
    assert sales["total"] == 1
    sale = sales["items"][0]
    assert sale["contact_id"] == contact["id"]
    assert sale["created_by_employee_id"] == employee["id"]
    assert sale["purchased_product"] == f"Tank {_product_counter}"


def test_completed_stage_does_not_duplicate_sale(client, login, lead_source_id, stage_id_for):
    headers, employee = login("admin")
    pid = _product_id(client, headers)
    contact = _make(client, headers, lead_source_id("meta"), phone="9600000076",
                    consumer_profile=None, interested_product_ids=[pid]).json()
    won = stage_id_for("won", "consumer")
    after_sales = stage_id_for("after_sales_referring", "consumer")

    for stage_id in (won, after_sales):
        response = client.post(
            f"/api/v1/contacts/{contact['id']}/stages",
            json={"stage_id": stage_id, "changed_by": employee["id"]},
            headers=headers,
        )
        assert response.status_code == 201, response.text

    assert client.get("/api/v1/sales", headers=headers).json()["total"] == 1


def test_multiple_interested_products_are_rejected(client, login, lead_source_id):
    headers, _ = login("admin")
    pid1 = _product_id(client, headers)
    pid2 = _product_id(client, headers)
    response = _make(client, headers, lead_source_id("meta"), phone="9600000077",
                     interested_product_ids=[pid1, pid2])
    assert response.status_code == 422
    assert "one interested product" in response.text.lower()


# ── Referral tracking ─────────────────────────────────────────────────────────

def test_referral_is_recorded_and_counted(client, login, lead_source_id):
    """referred_by_id links two contacts; referrals_count on the referrer increases."""
    headers, _ = login("admin")
    referrer = _make(client, headers, lead_source_id("meta"), phone="9600000080").json()
    referee = _make(client, headers, lead_source_id("meta"), phone="9600000081",
                    referred_by_id=referrer["id"]).json()

    assert referee["referred_by"]["id"] == referrer["id"]

    referrer_detail = client.get(f"/api/v1/contacts/{referrer['id']}", headers=headers).json()
    assert referrer_detail["referrals_count"] == 1


def test_self_referral_is_rejected(client, login, lead_source_id):
    headers, _ = login("admin")
    contact = _make(client, headers, lead_source_id("meta"), phone="9600000082").json()
    r = client.put(f"/api/v1/contacts/{contact['id']}",
                   json={"referred_by_id": contact["id"]},
                   headers=headers)
    assert r.status_code == 400
    assert "cannot refer itself" in r.json()["detail"]


def test_referral_to_deleted_contact_is_rejected(client, login, lead_source_id):
    headers, _ = login("admin")
    referrer = _make(client, headers, lead_source_id("meta"), phone="9600000083").json()
    client.delete(f"/api/v1/contacts/{referrer['id']}", headers=headers)
    r = _make(client, headers, lead_source_id("meta"), phone="9600000084",
              referred_by_id=referrer["id"])
    assert r.status_code == 400
