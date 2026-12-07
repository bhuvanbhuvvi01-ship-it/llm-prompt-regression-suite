"""Worker queue semantics (claiming, stale recovery, resume, cancellation, failure) and the seed."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from promptsuite.api.db import get_sessionmaker
from promptsuite.api.models import Run, RunResult, User
from promptsuite.api.seed import seed
from promptsuite.api.worker import RunWorker
from promptsuite.engine.providers import TargetSpec, build_provider
from promptsuite.engine.providers.base import CompletionRequest, CompletionResult
from tests.conftest import auth


def queue(client: TestClient, token: str, suite: str = "ticket-triage", **body: object) -> str:
    res = client.post(f"/api/suites/{suite}/runs", json=body, headers=auth(token))
    assert res.status_code == 202, res.text
    return str(res.json()["run"]["id"])


@pytest.mark.usefixtures("project_data")
def test_claim_is_exclusive_and_fifo(client: TestClient, admin: dict[str, str]) -> None:
    first, second = queue(client, admin["token"]), queue(client, admin["token"])
    w1, w2 = RunWorker(get_sessionmaker()), RunWorker(get_sessionmaker())
    assert w1.claim_next() == first and w2.claim_next() == second and w1.claim_next() is None


@pytest.mark.usefixtures("project_data")
def test_stale_runs_are_requeued_and_resumed(client: TestClient, admin: dict[str, str]) -> None:
    run_id = queue(client, admin["token"], "reply-quality")
    worker = RunWorker(get_sessionmaker())
    assert worker.claim_next() == run_id
    # Simulate a crash after one result was stored and the heartbeat went stale.
    from promptsuite.engine.results import CaseResult

    worker._persist(
        run_id, CaseResult(case_key="refund-priya", case_name="pre-crash", model="local/echo-v1", status="passed", output="kept", score=1.0)
    )
    with get_sessionmaker()() as db:
        run = db.get(Run, run_id)
        assert run is not None
        run.heartbeat_at = datetime.now(UTC) - timedelta(hours=1)
        db.commit()
    assert worker.recover_stale() == 1
    asyncio.run(worker.drain())
    with get_sessionmaker()() as db:
        run = db.get(Run, run_id)
        assert run is not None and run.status == "completed" and run.completed_jobs == 4
        kept = db.scalar(select(RunResult).where(RunResult.run_id == run_id, RunResult.case_key == "refund-priya"))
        assert kept is not None and kept.output == "kept"  # not re-executed


@pytest.mark.usefixtures("project_data")
def test_cancel_while_running(client: TestClient, admin: dict[str, str]) -> None:
    run_id = queue(client, admin["token"])
    client.post(f"/api/runs/{run_id}/cancel", headers=auth(admin["token"]))  # queued -> cancelled immediately
    run_id = queue(client, admin["token"], models=["local/classifier-v1", "local/classifier-v2"])
    worker = RunWorker(get_sessionmaker())

    async def scenario() -> None:
        await worker.tick()
        await asyncio.sleep(0.2)
        await asyncio.to_thread(client.post, f"/api/runs/{run_id}/cancel", headers=auth(admin["token"]))
        await asyncio.wait(list(worker.active.values()))

    asyncio.run(scenario())
    run = client.get(f"/api/runs/{run_id}", headers=auth(admin["token"])).json()["run"]
    assert run["status"] == "cancelled" and 0 < run["completedJobs"] < 26


@pytest.mark.usefixtures("project_data")
def test_provider_crash_marks_run_failed(client: TestClient, admin: dict[str, str]) -> None:
    run_id = queue(client, admin["token"], "reply-quality")

    class Exploding:
        async def complete(self, request: CompletionRequest) -> CompletionResult:
            raise RuntimeError("driver bug")

        async def aclose(self) -> None:
            return None

    asyncio.run(RunWorker(get_sessionmaker(), provider_factory=lambda _: Exploding()).drain())
    run = client.get(f"/api/runs/{run_id}", headers=auth(admin["token"])).json()["run"]
    assert run["status"] == "failed" and "driver bug" in run["error"]


@pytest.mark.usefixtures("project_data")
def test_concurrent_runs_respect_worker_limit(client: TestClient, admin: dict[str, str]) -> None:
    ids = [queue(client, admin["token"], "reply-quality") for _ in range(3)]
    worker = RunWorker(get_sessionmaker())
    worker.settings.worker_max_concurrent_runs = 2
    try:

        async def scenario() -> int:
            started = await worker.tick()
            await asyncio.wait(list(worker.active.values()))
            return started

        assert asyncio.run(scenario()) == 2
        asyncio.run(worker.drain())
    finally:
        worker.settings.worker_max_concurrent_runs = 2
    statuses = {client.get(f"/api/runs/{i}", headers=auth(admin["token"])).json()["run"]["status"] for i in ids}
    assert statuses == {"completed"}


def test_build_provider_kinds() -> None:
    from promptsuite.engine.providers import ProviderEnv

    env = ProviderEnv.from_env({})
    assert type(build_provider(TargetSpec(name="a", provider="openai", provider_model="m"), env)).__name__ == "OpenAICompatibleProvider"
    assert type(build_provider(TargetSpec(name="b", provider="anthropic", provider_model="m"), env)).__name__ == "AnthropicProvider"


def test_seed_is_idempotent_and_creates_regressions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEED_API_TOKEN", "pst_seeded-ci-token-1234567890")
    assert seed() is True
    assert seed() is False  # skipped: data exists
    with get_sessionmaker()() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 3
        runs = db.scalars(select(Run)).all()
        assert len(runs) == 12 and all(r.status == "completed" for r in runs)
        failed_gates = [r.label for r in runs if not r.summary["gate"]["passed"]]
        assert any("classifier-v2" in label for label in failed_gates) and any("prompt v3" in label for label in failed_gates)
        assert max(datetime.now(UTC) - r.created_at for r in runs) > timedelta(days=6)
    from promptsuite.api.main import create_app

    with TestClient(create_app()) as c:
        assert c.get("/api/auth/me", headers=auth("pst_seeded-ci-token-1234567890")).status_code == 200
    assert seed(force=True, runs=False) is True
    with get_sessionmaker()() as db:
        assert db.scalar(select(func.count()).select_from(Run)) == 0


def test_seed_requires_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SEED_PASSWORD")
    with pytest.raises(SystemExit):
        seed()
