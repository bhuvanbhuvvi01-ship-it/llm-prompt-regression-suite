"""Auth, sessions, API tokens, RBAC, structured errors and rate limiting."""

import pytest
from fastapi.testclient import TestClient

from promptsuite.api.config import get_settings
from tests.conftest import PASSWORD, auth, promote, register


def test_health(client: TestClient) -> None:
    res = client.get("/health")
    assert res.status_code == 200 and res.json()["status"] == "ok" and res.json()["worker"] == "external"


def test_first_user_is_admin_then_viewers(client: TestClient) -> None:
    assert register(client, "first@example.com")["role"] == "ADMIN"
    assert register(client, "second@example.com")["role"] == "VIEWER"


def test_session_cookie_is_httponly_and_authenticates(client: TestClient) -> None:
    res = client.post("/api/auth/register", json={"email": "Cookie@Example.com", "name": "C", "password": PASSWORD})
    cookie = res.headers["set-cookie"]
    assert "ps_session=" in cookie and "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    assert "token" not in res.json()  # the JWT never reaches JavaScript
    me = client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["user"]["email"] == "cookie@example.com"
    client.post("/api/auth/logout")
    client.cookies.clear()
    assert client.get("/api/auth/me").status_code == 401


def test_login_errors_and_duplicates(client: TestClient) -> None:
    register(client, "a@example.com")
    res = client.post("/api/auth/login", json={"email": "a@example.com", "password": "wrong-password"})
    assert res.status_code == 401 and res.json()["error"] == {"code": "UNAUTHORIZED", "message": "Invalid email or password"}
    assert client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "x"}).status_code == 401
    dup = client.post("/api/auth/register", json={"email": "A@example.com", "name": "A", "password": PASSWORD})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "CONFLICT"


def test_strict_validation_errors(client: TestClient) -> None:
    res = client.post("/api/auth/register", json={"email": "not-an-email", "name": " ", "password": "short", "extra": 1})
    assert res.status_code == 400
    body = res.json()["error"]
    assert body["code"] == "VALIDATION_ERROR"
    paths = {d["path"] for d in body["details"]}
    assert {"email", "name", "password", "extra"} <= paths


def test_unauthenticated_and_bad_tokens(client: TestClient) -> None:
    assert client.get("/api/prompts").status_code == 401
    assert client.get("/api/prompts", headers=auth("garbage")).status_code == 401
    res = client.get("/api/prompts", headers=auth("pst_unknown-token-value-xyz"))
    assert res.status_code == 401 and "API token" in res.json()["error"]["message"]


def test_unknown_route_is_structured_404(client: TestClient) -> None:
    res = client.get("/api/nope")
    assert res.status_code == 404 and res.json()["error"]["code"] == "NOT_FOUND"


def test_api_tokens_lifecycle(client: TestClient) -> None:
    admin = register(client, "admin@example.com")
    created = client.post("/api/tokens", json={"name": "CI", "expiresInDays": 30}, headers=auth(admin["token"]))
    assert created.status_code == 201
    secret, meta = created.json()["token"], created.json()["apiToken"]
    assert secret.startswith("pst_") and meta["displayPrefix"] == secret[:10] and meta["expiresAt"]
    assert client.get("/api/auth/me", headers=auth(secret)).json()["user"]["role"] == "ADMIN"
    listed = client.get("/api/tokens", headers=auth(admin["token"])).json()["data"]
    assert listed[0]["lastUsedAt"] is not None and "token" not in listed[0]
    assert client.delete(f"/api/tokens/{meta['id']}", headers=auth(admin["token"])).status_code == 204
    assert client.get("/api/auth/me", headers=auth(secret)).status_code == 401
    other = register(client, "other@example.com")
    assert client.delete(f"/api/tokens/{meta['id']}", headers=auth(other["token"])).status_code == 404


def test_expired_token_is_rejected(client: TestClient) -> None:
    from datetime import UTC, datetime, timedelta

    from promptsuite.api.db import get_sessionmaker
    from promptsuite.api.models import ApiToken

    admin = register(client, "admin@example.com")
    created = client.post("/api/tokens", json={"name": "old"}, headers=auth(admin["token"])).json()
    with get_sessionmaker()() as db:
        token = db.get(ApiToken, created["apiToken"]["id"])
        assert token is not None
        token.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()
    assert client.get("/api/auth/me", headers=auth(created["token"])).status_code == 401


def test_rbac_matrix(client: TestClient) -> None:
    admin = register(client, "admin@example.com")
    editor = register(client, "editor@example.com")
    viewer = register(client, "viewer@example.com")
    promote(client, admin["token"], editor["id"], "EDITOR")
    prompt = {"slug": "pp", "name": "P", "version": {"userTemplate": "Hi {{name}}"}}
    # Viewers read but cannot write.
    assert client.get("/api/prompts", headers=auth(viewer["token"])).status_code == 200
    res = client.post("/api/prompts", json=prompt, headers=auth(viewer["token"]))
    assert res.status_code == 403 and res.json()["error"]["code"] == "FORBIDDEN"
    # Editors write prompts but cannot manage users or model targets.
    assert client.post("/api/prompts", json=prompt, headers=auth(editor["token"])).status_code == 201
    assert client.get("/api/users", headers=auth(editor["token"])).status_code == 403
    model = {"name": "local/x", "provider": "local", "providerModel": "echo-v1", "config": {"behaviour": "echo"}}
    assert client.post("/api/models", json=model, headers=auth(editor["token"])).status_code == 403
    assert client.delete("/api/prompts/pp", headers=auth(editor["token"])).status_code == 403
    # Admins do everything.
    assert client.post("/api/models", json=model, headers=auth(admin["token"])).status_code == 201
    assert client.get("/api/users", headers=auth(admin["token"])).status_code == 200
    assert client.delete("/api/prompts/pp", headers=auth(admin["token"])).status_code == 204
    # Role changes apply immediately, and the last admin cannot be demoted.
    promote(client, admin["token"], viewer["id"], "EDITOR")
    assert client.post("/api/prompts", json={**prompt, "slug": "pq"}, headers=auth(viewer["token"])).status_code == 201
    res = client.patch(f"/api/users/{admin['id']}/role", json={"role": "VIEWER"}, headers=auth(admin["token"]))
    assert res.status_code == 400 and "last remaining admin" in res.json()["error"]["message"]
    assert client.patch("/api/users/usr_missing/role", json={"role": "VIEWER"}, headers=auth(admin["token"])).status_code == 404


@pytest.mark.parametrize(
    ("setting", "method", "path", "body"),
    [
        ("auth_rate_limit_per_minute", "post", "/api/auth/login", {"email": "x@example.com", "password": "nope"}),
        ("rate_limit_per_minute", "get", "/api/prompts", None),
        ("run_rate_limit_per_minute", "post", "/api/suites/missing/runs", {}),
    ],
)
def test_rate_limits_return_429_per_route_group(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, setting: str, method: str, path: str, body: object
) -> None:
    admin = register(client, "admin@example.com")
    monkeypatch.setattr(get_settings(), setting, 3)
    from promptsuite.api import ratelimit

    ratelimit.reset()
    headers = auth(admin["token"])
    statuses = [
        getattr(client, method)(path, headers=headers, **({"json": body} if body is not None else {})).status_code for _ in range(4)
    ]
    assert statuses[:3] != [429, 429, 429] and statuses[3] == 429
    res = getattr(client, method)(path, headers=headers, **({"json": body} if body is not None else {}))
    assert res.status_code == 429 and res.json()["error"]["code"] == "RATE_LIMITED" and int(res.headers["retry-after"]) > 0


def test_rate_limit_window_math() -> None:
    from promptsuite.api import ratelimit

    ratelimit.reset()
    assert ratelimit.hit("k", 2, now=120.0)[:2] == (True, 1)
    assert ratelimit.hit("k", 2, now=121.0)[:2] == (True, 0)
    allowed, remaining, retry = ratelimit.hit("k", 2, now=150.0)
    assert not allowed and remaining == 0 and retry == 30
    assert ratelimit.hit("k", 2, now=180.0)[0]  # new window
