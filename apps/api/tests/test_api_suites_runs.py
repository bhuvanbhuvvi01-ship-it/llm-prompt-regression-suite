"""Suites, cases, runs (worker execution), baselines, regression evaluation, diffs, reports, stats."""

import xml.etree.ElementTree as ET
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import auth, drain, promote, register, start_and_finish

pytestmark = pytest.mark.usefixtures("project_data")


def test_suite_listing_and_detail(client: TestClient, admin: dict[str, str]) -> None:
    h = auth(admin["token"])
    suites = client.get("/api/suites", headers=h).json()["data"]
    assert [s["slug"] for s in suites] == ["reply-quality", "order-extraction", "ticket-triage"] or len(suites) == 3
    triage = client.get("/api/suites/ticket-triage", headers=h).json()["suite"]
    assert triage["caseCount"] == 13 and len(triage["cases"]) == 13 and triage["promptVersion"] == 2
    assert triage["gate"]["min_pass_rate"] == 0.9 and triage["prompt"]["latestVersion"] == 3 and triage["lastRun"] is None


def test_create_suite_and_case_crud(client: TestClient, admin: dict[str, str]) -> None:
    h = auth(admin["token"])
    body: dict[str, Any] = {
        "slug": "mini",
        "name": "Mini",
        "promptId": "support-ticket-classifier",
        "promptVersion": 2,
        "defaultModels": ["local/classifier-v1"],
        "defaultAssertions": [{"type": "json_valid"}],
        "gate": {"min_pass_rate": 1.0},
        "cases": [
            {
                "key": "a",
                "name": "A",
                "variables": {"ticket": "refund please"},
                "assertions": [{"type": "exact", "path": "label", "value": "billing"}],
            }
        ],
    }
    res = client.post("/api/suites", json=body, headers=h)
    assert res.status_code == 201, res.text
    assert res.json()["suite"]["gate"]["max_new_failures"] == 0  # defaults filled in
    assert client.post("/api/suites", json=body, headers=h).status_code == 409
    bad = [
        {**body, "slug": "x2", "cases": [body["cases"][0], body["cases"][0]]},
        {**body, "slug": "x3", "defaultAssertions": [{"type": "regex", "pattern": "("}]},
        {**body, "slug": "x4", "gate": {"min_pass_rate": 2}},
        {**body, "slug": "x5", "defaultModels": ["nope"]},
    ]
    for b in bad:
        assert client.post("/api/suites", json=b, headers=h).status_code == 400, b["slug"]
    assert client.post("/api/suites", json={**body, "slug": "x6", "promptVersion": 9}, headers=h).status_code == 404
    case = client.post("/api/suites/mini/cases", json={"key": "b", "name": "B", "variables": {"ticket": "app crash"}}, headers=h)
    assert case.status_code == 201 and case.json()["case"]["position"] == 1
    assert client.post("/api/suites/mini/cases", json={"key": "b", "name": "dup"}, headers=h).status_code == 409
    cid = case.json()["case"]["id"]
    upd = client.patch(
        f"/api/suites/mini/cases/{cid}", json={"enabled": False, "assertions": [{"type": "contains", "value": "technical"}]}, headers=h
    )
    assert upd.json()["case"]["enabled"] is False
    assert client.patch(f"/api/suites/mini/cases/{cid}", json={"assertions": [{"type": "nope"}]}, headers=h).status_code == 400
    assert client.delete(f"/api/suites/mini/cases/{cid}", headers=h).status_code == 204
    patched = client.patch("/api/suites/mini", json={"promptVersion": None, "concurrency": 2}, headers=h).json()["suite"]
    assert patched["promptVersion"] is None and patched["concurrency"] == 2
    assert client.delete("/api/suites/mini", headers=h).status_code == 204


def test_run_lifecycle_baseline_and_regression(client: TestClient, admin: dict[str, str]) -> None:
    h = auth(admin["token"])
    queued = client.post("/api/suites/ticket-triage/runs", json={"label": "base"}, headers=h)
    assert queued.status_code == 202 and queued.json()["run"]["status"] == "queued" and queued.json()["run"]["totalJobs"] == 13
    drain()
    base = client.get(f"/api/runs/{queued.json()['run']['id']}", headers=h).json()["run"]
    assert base["status"] == "completed" and base["completedJobs"] == 13 and base["promptVersion"] == 2
    assert base["passRate"] == pytest.approx(12 / 13, abs=1e-3) and base["summary"]["gate"]["passed"] is True
    assert (
        client.put("/api/suites/ticket-triage/baseline", json={"runId": base["id"]}, headers=h).json()["suite"]["baselineRunId"]
        == base["id"]
    )

    cand = start_and_finish(
        client, admin["token"], "ticket-triage", models=["local/classifier-v1", "local/classifier-v2"], label="bake-off"
    )
    assert cand["summary"]["gate"]["passed"] is False and cand["summary"]["newlyFailing"] == 2
    ev = client.get(f"/api/runs/{cand['id']}/evaluation", headers=h).json()
    assert ev["baseline"]["id"] == base["id"] and ev["comparison"]["newlyFailing"] == 2
    v2 = next(m for m in ev["comparison"]["models"] if m["model"] == "local/classifier-v2")
    assert v2["baselineModel"] == "local/classifier-v1" and v2["newlyFailing"] == 2 and v2["costUsd"]["deltaPct"] > 30
    assert {c["caseKey"] for c in ev["comparison"]["cases"] if c["change"] == "newly_failing"} == {
        "refund-double-charge",
        "invoice-download",
    }
    assert ev["gate"]["passed"] is False
    no_base = client.get(f"/api/runs/{cand['id']}/evaluation?baseline=none", headers=h).json()
    assert no_base["comparison"] is None and no_base["baseline"] is None

    # Results filters and the side-by-side case view with word diffs.
    failed = client.get(f"/api/runs/{cand['id']}/results?status=failed&model=local/classifier-v2", headers=h).json()["data"]
    assert {r["caseKey"] for r in failed} >= {"refund-double-charge", "invoice-download"}
    detail = client.get(f"/api/runs/{cand['id']}/cases/refund-double-charge", headers=h).json()
    assert [r["model"] for r in detail["results"]] == ["local/classifier-v1", "local/classifier-v2"]
    assert detail["baselineRunId"] == base["id"] and detail["variables"]["ticket"].startswith("I was charged")
    kinds = [(d["kind"], d["right"]["model"]) for d in detail["diffs"]]
    assert kinds == [("model", "local/classifier-v2"), ("baseline", "local/classifier-v1"), ("baseline", "local/classifier-v2")]
    model_diff = detail["diffs"][0]
    assert any(op["op"] == "delete" and "billing" in op["text"] for op in model_diff["ops"])
    assert any(op["op"] == "insert" and "other" in op["text"] for op in model_diff["ops"])
    assert detail["diffs"][1]["identical"] is True
    assert client.get(f"/api/runs/{cand['id']}/cases/nope", headers=h).status_code == 404

    # Reports and snapshot.
    md = client.get(f"/api/runs/{cand['id']}/report.md", headers=h)
    assert md.headers["content-type"].startswith("text/markdown") and "❌ Gate failed" in md.text
    xml = client.get(f"/api/runs/{cand['id']}/report.xml", headers=h)
    assert ET.fromstring(xml.content).get("tests") == str(26 + len(ev["gate"]["checks"]))
    snap = client.get(f"/api/runs/{cand['id']}/snapshot", headers=h).json()
    assert snap["suite"] == "ticket-triage" and len(snap["results"]) == 26 and "case_key" in snap["results"][0]

    # Trend + listing + stats.
    trend = client.get("/api/suites/ticket-triage/trend", headers=h).json()["data"]
    assert [p["isBaseline"] for p in trend] == [True, False] and len(trend[1]["models"]) == 2
    runs = client.get("/api/runs?suite=ticket-triage&pageSize=1", headers=h).json()
    assert runs["total"] == 2 and runs["totalPages"] == 2 and len(runs["data"]) == 1
    assert client.get("/api/runs?status=bogus", headers=h).status_code == 400
    stats = client.get("/api/stats/overview", headers=h).json()
    assert stats["totals"]["runs"] == 2 and stats["totals"]["gateFailures"] == 1 and len(stats["passRateTrend"]) == 2
    assert {m["model"] for m in stats["models"]} == {"local/classifier-v1", "local/classifier-v2"}


def test_run_validation(client: TestClient, admin: dict[str, str]) -> None:
    h = auth(admin["token"])
    assert client.post("/api/suites/missing/runs", json={}, headers=h).status_code == 404
    res = client.post("/api/suites/ticket-triage/runs", json={"models": ["ghost"]}, headers=h)
    assert res.status_code == 400 and "Unknown model target" in res.json()["error"]["details"][0]["message"]
    assert client.post("/api/suites/ticket-triage/runs", json={"gitSha": "not-hex!"}, headers=h).status_code == 400
    assert client.post("/api/suites/ticket-triage/runs", json={"promptVersion": 42}, headers=h).status_code == 404
    client.post("/api/models", json={"name": "openai/gpt-4o-mini", "provider": "openai", "providerModel": "gpt-4o-mini"}, headers=h)
    unconfigured = client.post("/api/suites/ticket-triage/runs", json={"models": ["openai/gpt-4o-mini"]}, headers=h)
    assert unconfigured.status_code == 400 and "not configured" in str(unconfigured.json())


def test_baseline_rules_and_cancel(client: TestClient, admin: dict[str, str]) -> None:
    h = auth(admin["token"])
    queued = client.post("/api/suites/order-extraction/runs", json={}, headers=h).json()["run"]
    res = client.put("/api/suites/order-extraction/baseline", json={"runId": queued["id"]}, headers=h)
    assert res.status_code == 400  # only completed runs
    cancelled = client.post(f"/api/runs/{queued['id']}/cancel", headers=h).json()["run"]
    assert cancelled["status"] == "cancelled"
    assert client.post(f"/api/runs/{queued['id']}/cancel", headers=h).status_code == 409
    drain()  # nothing left to run
    assert client.get(f"/api/runs/{queued['id']}", headers=h).json()["run"]["status"] == "cancelled"
    other = start_and_finish(client, admin["token"], "reply-quality")
    assert client.put("/api/suites/order-extraction/baseline", json={"runId": other["id"]}, headers=h).status_code == 404
    assert client.get(f"/api/runs/{queued['id']}/evaluation?baseline={other['id']}", headers=h).status_code == 400
    assert client.put("/api/suites/order-extraction/baseline", json={"runId": None}, headers=h).json()["suite"]["baselineRunId"] is None


def test_viewer_cannot_start_runs(client: TestClient, admin: dict[str, str]) -> None:
    viewer = register(client, "viewer@example.com")
    assert client.post("/api/suites/ticket-triage/runs", json={}, headers=auth(viewer["token"])).status_code == 403
    editor = register(client, "editor@example.com")
    promote(client, admin["token"], editor["id"], "EDITOR")
    assert client.post("/api/suites/ticket-triage/runs", json={}, headers=auth(editor["token"])).status_code == 202


def test_judge_and_extractor_suites_run_for_real(client: TestClient, admin: dict[str, str]) -> None:
    reply = start_and_finish(client, admin["token"], "reply-quality", models=["local/echo-v1", "local/echo-terse"])
    models = {m["model"]: m for m in reply["summary"]["models"]}
    assert models["local/echo-v1"]["passRate"] == 1.0 and models["local/echo-terse"]["passRate"] == 0.0
    extraction = start_and_finish(client, admin["token"], "order-extraction", models=["local/extractor-v2"])
    assert extraction["passRate"] < 0.5
