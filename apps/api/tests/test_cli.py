"""`promptsuite` CLI: local mode, gate exit codes, artefacts, and remote mode against a live server."""

import json
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from promptsuite.api.db import get_sessionmaker
from promptsuite.api.main import create_app
from promptsuite.api.worker import EmbeddedWorker, RunWorker
from promptsuite.cli.main import EXIT_GATE_FAILED, EXIT_OK, EXIT_RUN_FAILED, EXIT_USAGE, main
from promptsuite.engine.results import RunSnapshot
from tests.conftest import EXAMPLE_CONFIG, auth, drain
from tests.fakes import free_port

CFG = str(EXAMPLE_CONFIG)


def run_cli(*args: str) -> int:
    return main(["run", "--config", CFG, "--no-step-summary", "-q", *args])


def test_validate(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate", "--config", CFG]) == EXIT_OK
    assert "3 suites" in capsys.readouterr().out


def test_validate_reports_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("version: 1\nsuites:\n  - slug: s\n    name: s\n    prompt: missing\n    models: [x]\n    cases: [{key: a, name: a}]\n")
    assert main(["validate", "--config", str(bad)]) == EXIT_USAGE
    assert "unknown prompt 'missing'" in capsys.readouterr().err
    assert main(["validate", "--config", str(tmp_path / "nope.yaml")]) == EXIT_USAGE


def test_usage_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # no promptsuite.yaml here
    assert main(["run", "--suite", "ticket-triage", "-q"]) == EXIT_USAGE
    assert run_cli("--suite", "does-not-exist") == EXIT_USAGE
    assert run_cli("--suite", "ticket-triage", "--model", "nope") == EXIT_USAGE
    assert run_cli("--suite", "ticket-triage", "--prompt-version", "99") == EXIT_USAGE
    assert main(["run", "--suite", "s", "--api-url", "http://x", "--config", CFG]) == EXIT_USAGE
    monkeypatch.delenv("PROMPTSUITE_TOKEN", raising=False)
    assert main(["run", "--suite", "s", "--api-url", "http://127.0.0.1:1"]) == EXIT_USAGE  # no token


def test_gate_passes_against_own_baseline_and_fails_on_regression(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.json"
    junit, md = tmp_path / "out" / "junit.xml", tmp_path / "out" / "summary.md"
    assert run_cli("--suite", "ticket-triage", "--update-baseline", "--baseline", str(baseline)) == EXIT_OK
    snap = RunSnapshot.model_validate_json(baseline.read_text())
    assert snap.suite == "ticket-triage" and snap.prompt_version == 2 and len(snap.results) == 13

    assert (
        run_cli("--suite", "ticket-triage", "--gate", "--baseline", str(baseline), "--junit", str(junit), "--markdown", str(md)) == EXIT_OK
    )
    assert "✅ Gate passed" in md.read_text()
    ET.fromstring(junit.read_bytes())

    # Model "upgrade" regresses accuracy, latency and cost.
    assert (
        run_cli(
            "--suite",
            "ticket-triage",
            "--model",
            "local/classifier-v2",
            "--gate",
            "--baseline",
            str(baseline),
            "--junit",
            str(junit),
            "--markdown",
            str(md),
        )
        == EXIT_GATE_FAILED
    )
    text = md.read_text()
    assert "❌ Gate failed" in text and "Double charge refund request" in text
    root = ET.fromstring(junit.read_bytes())
    assert int(root.get("failures", "0")) > 0

    # Prompt change (v3 drops the shipping label) regresses with the same model.
    assert run_cli("--suite", "ticket-triage", "--prompt-version", "3", "--gate", "--baseline", str(baseline)) == EXIT_GATE_FAILED
    # Without --gate the run reports but exits 0.
    assert run_cli("--suite", "ticket-triage", "--prompt-version", "3", "--baseline", str(baseline)) == EXIT_OK


def test_explicit_config_wins_over_api_url_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPTSUITE_API_URL", "http://127.0.0.1:1")
    assert run_cli("--suite", "reply-quality") == EXIT_OK  # local mode, env ignored
    monkeypatch.delenv("PROMPTSUITE_TOKEN", raising=False)
    assert main(["run", "--suite", "reply-quality", "-q"]) == EXIT_USAGE  # env selects remote mode: token required


def test_committed_example_baselines_pass(tmp_path: Path) -> None:
    for suite in ("ticket-triage", "order-extraction", "reply-quality"):
        assert run_cli("--suite", suite, "--gate", "--baseline", str(EXAMPLE_CONFIG.parent / "baselines" / f"{suite}.json")) == EXIT_OK, (
            suite
        )


def test_json_output_and_step_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    summary = tmp_path / "step.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    code = main(
        [
            "run",
            "--config",
            CFG,
            "--suite",
            "reply-quality",
            "--model",
            "local/echo-terse",
            "--gate",
            "--json",
            "-q",
            "--baseline",
            str(tmp_path / "none.json"),
        ]
    )
    assert code == EXIT_GATE_FAILED
    data = json.loads(capsys.readouterr().out)
    assert data["gate"]["passed"] is False and data["comparison"] is None and data["summaries"][0]["model"] == "local/echo-terse"
    assert "reply-quality" in summary.read_text()


@pytest.fixture
def live_server() -> Iterator[str]:
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    worker = EmbeddedWorker(RunWorker(get_sessionmaker()))
    worker.worker.settings.worker_poll_interval_s = 0.1
    worker.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        worker.stop()
        worker.worker.settings.worker_poll_interval_s = 1.0
        server.should_exit = True
        thread.join(5)


@pytest.mark.usefixtures("project_data")
def test_remote_mode_end_to_end(
    client: TestClient, admin: dict[str, str], live_server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = client.post("/api/tokens", json={"name": "ci"}, headers=auth(admin["token"])).json()["token"]
    monkeypatch.setenv("PROMPTSUITE_TOKEN", token)
    monkeypatch.setenv("GITHUB_SHA", "abc1234")
    monkeypatch.setenv("CI", "true")
    # Pin a baseline run first.
    res = client.post("/api/suites/ticket-triage/runs", json={"label": "baseline"}, headers=auth(admin["token"]))
    baseline_id = res.json()["run"]["id"]
    drain()
    assert client.put("/api/suites/ticket-triage/baseline", json={"runId": baseline_id}, headers=auth(admin["token"])).status_code == 200

    junit = tmp_path / "remote.xml"
    args = ["run", "--suite", "ticket-triage", "--api-url", live_server, "--gate", "--no-step-summary", "-q", "--poll-interval", "0.1"]
    assert main([*args, "--junit", str(junit)]) == EXIT_OK
    assert ET.fromstring(junit.read_bytes()).get("name") == "promptsuite:ticket-triage"
    assert main([*args, "--model", "local/classifier-v2"]) == EXIT_GATE_FAILED

    runs = client.get("/api/runs?suite=ticket-triage", headers=auth(admin["token"])).json()["data"]
    assert runs[0]["source"] == "ci" and runs[0]["gitSha"] == "abc1234" and runs[0]["models"] == ["local/classifier-v2"]

    assert main([*args, "--model", "unknown-model"]) == EXIT_RUN_FAILED
    monkeypatch.setenv("PROMPTSUITE_TOKEN", "pst_wrong-token-value-123456")
    assert main(args) == EXIT_RUN_FAILED
