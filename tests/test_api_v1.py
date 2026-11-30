"""The /api/v1 layer: the same routes under a versioned prefix, with the same auth."""
from seed_data import MOBILE_APP, PASSWORD, email_of


def test_v1_health(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "api_version": "v1"}


def test_v1_login_works(client):
    body = {"email": email_of("admin"), "password": PASSWORD}
    v1 = client.post("/api/v1/auth/login", json=body, headers=MOBILE_APP)
    assert v1.status_code == 200, v1.text
    assert v1.json()["employee"]["email"] == email_of("admin")


def test_v1_routes_keep_their_auth(client):
    assert client.get("/api/v1/employees").status_code == 401


def test_api_routes_are_not_served_at_root(client):
    assert client.get("/employees").status_code == 404
    assert client.post("/auth/login", json={}, headers=MOBILE_APP).status_code == 404


def test_v1_platform_routes(client):
    assert client.get("/api/v1/platform/tenants").status_code == 200
