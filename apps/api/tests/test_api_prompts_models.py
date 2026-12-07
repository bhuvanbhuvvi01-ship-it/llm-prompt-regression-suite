"""Prompts with version history and diffs, model targets, providers and the playground."""

from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import auth


def create_prompt(client: TestClient, token: str, slug: str = "greeter", **version: Any) -> dict[str, Any]:
    body = {
        "slug": slug,
        "name": "Greeter",
        "description": "Says hi",
        "version": {"systemTemplate": "Be kind.", "userTemplate": "Hi {{ name }}", **version},
    }
    res = client.post("/api/prompts", json=body, headers=auth(token))
    assert res.status_code == 201, res.text
    return dict(res.json()["prompt"])


def test_prompt_versions_and_history(client: TestClient, admin: dict[str, str]) -> None:
    h = auth(admin["token"])
    p = create_prompt(client, admin["token"])
    assert p["latestVersion"] == 1 and p["versions"][0]["variables"] == ["name"] and p["versions"][0]["message"] == "Initial version"
    # New versions need a message and an actual change.
    res = client.post("/api/prompts/greeter/versions", json={"userTemplate": "Hello {{name}} from {{team}}"}, headers=h)
    assert res.status_code == 400 and res.json()["error"]["details"][0]["path"] == "message"
    res = client.post(
        "/api/prompts/greeter/versions", json={"systemTemplate": "Be kind.", "userTemplate": "Hi {{ name }}", "message": "noop"}, headers=h
    )
    assert res.status_code == 409
    v2 = client.post(
        "/api/prompts/greeter/versions",
        json={
            "systemTemplate": "Be kind and brief.",
            "userTemplate": "Hello {{name}} from {{team}}",
            "message": "Add team",
            "temperature": 0.3,
        },
        headers=h,
    )
    assert v2.status_code == 201 and v2.json()["version"]["version"] == 2 and v2.json()["version"]["variables"] == ["name", "team"]
    detail = client.get(f"/api/prompts/{p['id']}", headers=h).json()["prompt"]
    assert [v["version"] for v in detail["versions"]] == [2, 1] and detail["versions"][0]["authorName"] == "admin"
    assert client.get("/api/prompts/greeter/versions/1", headers=h).json()["version"]["userTemplate"] == "Hi {{ name }}"
    assert client.get("/api/prompts/greeter/versions/9", headers=h).status_code == 404
    listed = client.get("/api/prompts", headers=h).json()["data"]
    assert listed[0]["versionCount"] == 2 and listed[0]["suiteCount"] == 0


def test_prompt_diff(client: TestClient, admin: dict[str, str]) -> None:
    h = auth(admin["token"])
    create_prompt(client, admin["token"], systemTemplate="Labels: billing, shipping\nAnswer briefly.")
    client.post(
        "/api/prompts/greeter/versions",
        json={"systemTemplate": "Labels: billing\nAnswer briefly.", "userTemplate": "Hi {{ name }} ({{tier}})", "message": "drop shipping"},
        headers=h,
    )
    d = client.get("/api/prompts/greeter/diff?from=1&to=2", headers=h).json()
    assert [line["op"] for line in d["system"]] == ["delete", "insert", "equal"]
    assert any(w["op"] == "delete" and "shipping" in w["text"] for w in d["system"][0]["words"])
    assert d["system"][0]["leftNo"] == 1 and d["system"][1]["rightNo"] == 1
    assert d["addedVariables"] == ["tier"] and d["removedVariables"] == [] and 0 < d["userSimilarity"] < 1
    assert d["from"]["version"] == 1 and d["to"]["version"] == 2
    assert client.get("/api/prompts/greeter/diff?from=1", headers=h).status_code == 400


def test_render_and_prompt_validation(client: TestClient, admin: dict[str, str]) -> None:
    h = auth(admin["token"])
    create_prompt(client, admin["token"])
    ok = client.post("/api/prompts/greeter/render", json={"variables": {"name": "Ana"}}, headers=h).json()
    assert ok["messages"] == [{"role": "system", "content": "Be kind."}, {"role": "user", "content": "Hi Ana"}]
    missing = client.post("/api/prompts/greeter/render", json={"variables": {}}, headers=h)
    assert missing.status_code == 400 and "name" in missing.json()["error"]["details"][0]["message"]
    for bad in (
        {"slug": "Bad Slug", "name": "x", "version": {"userTemplate": "u"}},
        {"slug": "ok-slug", "name": "x", "version": {"userTemplate": ""}},
    ):
        assert client.post("/api/prompts", json=bad, headers=h).status_code == 400
    assert (
        client.post("/api/prompts", json={"slug": "greeter", "name": "dup", "version": {"userTemplate": "u"}}, headers=h).status_code == 409
    )
    assert client.patch("/api/prompts/greeter", json={"name": "Renamed"}, headers=h).json()["prompt"]["name"] == "Renamed"


def test_cannot_delete_prompt_used_by_suite(client: TestClient, admin: dict[str, str]) -> None:
    h = auth(admin["token"])
    create_prompt(client, admin["token"])
    client.post("/api/suites", json={"slug": "s1", "name": "S", "promptId": "greeter"}, headers=h)
    assert client.delete("/api/prompts/greeter", headers=h).status_code == 409


def test_model_targets_crud_and_validation(client: TestClient, admin: dict[str, str]) -> None:
    h = auth(admin["token"])
    created = client.post(
        "/api/models",
        json={
            "name": "local/cls",
            "provider": "local",
            "providerModel": "keyword-classifier-v1",
            "config": {"behaviour": "keyword-classifier", "labels": {"a": ["x"]}},
        },
        headers=h,
    )
    assert created.status_code == 201
    m = created.json()["model"]
    assert m["inputPricePerMtok"] == 0.5 and m["available"]  # default pricing table applied
    bad_local = client.post(
        "/api/models", json={"name": "local/bad", "provider": "local", "providerModel": "x", "config": {"behaviour": "nope"}}, headers=h
    )
    assert bad_local.status_code == 400
    secret = client.post(
        "/api/models",
        json={"name": "openai/x", "provider": "openai", "providerModel": "gpt-4o-mini", "config": {"api_key": "sk-123"}},
        headers=h,
    )
    assert secret.status_code == 400 and "never stored" in str(secret.json())
    remote = client.post(
        "/api/models",
        json={
            "name": "ollama/llama3",
            "provider": "openai",
            "providerModel": "llama3",
            "config": {"base_url": "http://localhost:11434/v1", "api_key_env": "OLLAMA_KEY"},
        },
        headers=h,
    ).json()["model"]
    assert remote["available"] is False  # OLLAMA_KEY is not set
    anth = client.post(
        "/api/models", json={"name": "anthropic/haiku", "provider": "anthropic", "providerModel": "claude-3-5-haiku-latest"}, headers=h
    ).json()["model"]
    assert anth["available"] is False and anth["inputPricePerMtok"] == 0.8
    assert (
        client.post(
            "/api/models",
            json={"name": "local/cls", "provider": "local", "providerModel": "echo-v1", "config": {"behaviour": "echo"}},
            headers=h,
        ).status_code
        == 409
    )
    patched = client.patch(f"/api/models/{m['id']}", json={"enabled": False, "inputPricePerMtok": 1.25}, headers=h).json()["model"]
    assert patched["enabled"] is False and patched["inputPricePerMtok"] == 1.25
    assert client.patch(f"/api/models/{m['id']}", json={"config": {"behaviour": "bogus"}}, headers=h).status_code == 400
    assert [x["name"] for x in client.get("/api/models", headers=h).json()["data"]] == ["anthropic/haiku", "local/cls", "ollama/llama3"]
    assert client.delete(f"/api/models/{m['id']}", headers=h).status_code == 204
    assert client.delete(f"/api/models/{m['id']}", headers=h).status_code == 404
    providers = client.get("/api/providers", headers=h).json()["data"]
    assert [p["configured"] for p in providers] == [True, False, False]


def test_playground(client: TestClient, admin: dict[str, str], project_data: None) -> None:
    h = auth(admin["token"])
    res = client.post(
        "/api/playground",
        json={
            "promptId": "support-ticket-classifier",
            "version": 2,
            "variables": {"ticket": "I need a refund"},
            "models": ["local/classifier-v1", "local/echo-v1"],
        },
        headers=h,
    )
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["messages"][1]["content"] == "<input>I need a refund</input>"
    assert out["results"][0]["output"] == '{"label": "billing", "confidence": 1.0}' and out["results"][0]["costUsd"] > 0
    bad = client.post(
        "/api/playground", json={"promptId": "support-ticket-classifier", "variables": {}, "models": ["local/echo-v1"]}, headers=h
    )
    assert bad.status_code == 400
    unknown = client.post(
        "/api/playground", json={"promptId": "support-ticket-classifier", "variables": {"ticket": "x"}, "models": ["nope"]}, headers=h
    )
    assert unknown.status_code == 400
