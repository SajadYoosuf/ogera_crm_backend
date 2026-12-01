"""Per-type rules: optional fields, profile endpoints, name-optional across all types."""


def _make(client, headers, source_id, **overrides):
    body = {
        "contact_type": "consumer",
        "name": "Test Contact",
        "phone": "9700000000",
        "lead_source_id": source_id,
        "district": "Calicut",
        "address": "MG Road",
        "consumer_profile": {"house_stage": "ready"},
    }
    body.update(overrides)
    return client.post("/api/v1/contacts", json=body, headers=headers)


# --- name is optional for every contact type ------------------------------------------------

def test_partner_without_name_succeeds(client, login, lead_source_id):
    headers, _ = login("admin")
    r = _make(client, headers, lead_source_id("meta"),
              phone="9700000001", name=None, contact_type="partner",
              consumer_profile=None,
              partner_profile={"profession_type": "plumber"})
    assert r.status_code == 201, r.text
    assert r.json()["name"] is None


# --- partner profile optional fields -------------------------------------------------------

def test_partner_profile_optional_fields_are_saved(client, login, lead_source_id):
    headers, _ = login("admin")
    r = _make(client, headers, lead_source_id("meta"), phone="9700000040",
              contact_type="partner", consumer_profile=None,
              partner_profile={
                  "profession_type": "architect",
                  "work_area": "Kozhikode",
              }).json()
    assert r["partner_profile"]["work_area"] == "Kozhikode"
    assert r["partner_profile"]["profession_type"] == "architect"


def test_partner_profile_update_changes_only_sent_fields(client, login, lead_source_id):
    headers, _ = login("admin")
    contact = _make(client, headers, lead_source_id("meta"), phone="9700000041",
                    contact_type="partner", consumer_profile=None,
                    partner_profile={"profession_type": "plumber", "work_area": "Feroke"}).json()
    updated = client.put(f"/api/v1/contacts/{contact['id']}",
                         json={"partner_profile": {"work_area": "Calicut"}},
                         headers=headers).json()
    assert updated["partner_profile"]["profession_type"] == "plumber"  # unchanged
    assert updated["partner_profile"]["work_area"] == "Calicut"         # updated
