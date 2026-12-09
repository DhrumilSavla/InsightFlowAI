from app.core.rate_limit import limiter
from tests.conftest import register, upload_sample


def test_register_login_me(client):
    u = register(client)
    r = client.get("/api/v1/auth/me", headers=u["headers"])
    assert r.status_code == 200
    assert r.json()["email"] == u["email"]
    assert "password_hash" not in r.json()

    r = client.post("/api/v1/auth/login", json={"email": u["email"].upper(), "password": u["password"]})
    assert r.status_code == 200
    assert r.json()["access_token"]


def test_duplicate_email_rejected(client):
    u = register(client)
    r = client.post("/api/v1/auth/register", json={"name": "X", "email": u["email"], "password": "password123"})
    assert r.status_code == 409


def test_weak_password_rejected(client):
    r = client.post("/api/v1/auth/register", json={"name": "X", "email": "weak@example.com", "password": "short"})
    assert r.status_code == 422
    r = client.post("/api/v1/auth/register", json={"name": "X", "email": "weak@example.com", "password": "onlyletters"})
    assert r.status_code == 422


def test_wrong_password_and_unknown_user(client):
    u = register(client)
    assert client.post("/api/v1/auth/login", json={"email": u["email"], "password": "wrongpass1"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "wrongpass1"}).status_code == 401


def test_protected_routes_require_valid_token(client):
    assert client.get("/api/v1/datasets").status_code == 401
    assert client.get("/api/v1/datasets", headers={"Authorization": "Bearer not-a-token"}).status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Basic abc"}).status_code == 401


def test_logout_invalidates_token(client):
    u = register(client)
    assert client.post("/api/v1/auth/logout", headers=u["headers"]).status_code == 204
    assert client.get("/api/v1/auth/me", headers=u["headers"]).status_code == 401


def test_ownership_isolation(client, user, other_user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    h = other_user["headers"]
    for path in (f"/api/v1/datasets/{ds['id']}", f"/api/v1/datasets/{ds['id']}/preview",
                 f"/api/v1/datasets/{ds['id']}/profile", f"/api/v1/analytics/{ds['id']}/kpis",
                 f"/api/v1/insights/{ds['id']}", f"/api/v1/reports/{ds['id']}"):
        assert client.get(path, headers=h).status_code == 404, path
    assert client.post(f"/api/v1/chat/{ds['id']}", headers=h, json={"question": "total revenue"}).status_code == 404
    assert client.delete(f"/api/v1/datasets/{ds['id']}", headers=h).status_code == 404
    assert client.post("/api/v1/dashboards", headers=h, json={"dataset_id": ds["id"], "dashboard_name": "x"}).status_code == 404
    assert all(d["id"] != ds["id"] for d in client.get("/api/v1/datasets", headers=h).json())
    # The owner still has access.
    assert client.get(f"/api/v1/datasets/{ds['id']}", headers=user["headers"]).status_code == 200


def test_login_rate_limit(client):
    limiter.enabled = True
    u = register(client)
    codes = [client.post("/api/v1/auth/login", json={"email": u["email"], "password": "wrongpass1"}).status_code
             for _ in range(15)]
    assert 429 in codes


def test_update_consent(client, user):
    r = client.patch("/api/v1/users/me", headers=user["headers"], json={"llm_consent": True, "name": "New Name"})
    assert r.status_code == 200
    assert r.json()["llm_consent"] is True and r.json()["name"] == "New Name"
    info = client.get("/api/v1/app/info", headers=user["headers"]).json()
    assert info["llm_configured"] is False
