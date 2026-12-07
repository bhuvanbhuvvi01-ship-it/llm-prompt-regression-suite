"""Background run worker.

Claims queued runs with `SELECT ... FOR UPDATE SKIP LOCKED` (so any number of workers can share
the queue), executes them with the engine's executor (bounded concurrency, timeouts, retries),
persists every result as it lands, heartbeats while running and requeues runs whose worker died.
Interrupted runs resume where they stopped: finished (case, model) pairs are not executed again.

Runs embedded in the API process (EMBEDDED_WORKER=true, the default) or standalone:

    python -m promptsuite.api.worker
"""

import asyncio
import logging
import signal
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from promptsuite.api.config import Settings, get_settings
from promptsuite.api.models import Run, RunResult, RunStatus
from promptsuite.api.services.runs import case_to_row, finalize
from promptsuite.api.services.targets import provider_env
from promptsuite.engine.assertions import EmbedFn
from promptsuite.engine.executor import CaseSpec, Executor, PromptSpec, RunPolicy
from promptsuite.engine.providers import Provider, ProviderEnv, TargetSpec, build_provider
from promptsuite.engine.providers.openai_compat import OpenAICompatibleProvider
from promptsuite.engine.results import CaseResult

logger = logging.getLogger("promptsuite.worker")
HEARTBEAT_S = 5.0


def _now() -> datetime:
    return datetime.now(UTC)


class RunWorker:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        settings: Settings | None = None,
        provider_factory: Callable[[TargetSpec], Provider] | None = None,
        env: ProviderEnv | None = None,
    ) -> None:
        self.sessions = session_factory
        self.settings = settings or get_settings()
        self.env = env or provider_env()
        self.provider_factory = provider_factory or (lambda spec: build_provider(spec, self.env))
        self.active: dict[str, asyncio.Task[None]] = {}

    # ------------------------------------------------------------ queue (sync DB work)

    def claim_next(self) -> str | None:
        with self.sessions() as db:
            run = db.scalar(
                select(Run).where(Run.status == RunStatus.QUEUED.value).order_by(Run.created_at).limit(1).with_for_update(skip_locked=True)
            )
            if run is None:
                return None
            now = _now()
            run.status = RunStatus.RUNNING.value
            run.started_at = run.started_at or now
            run.heartbeat_at = now
            db.commit()
            return run.id

    def recover_stale(self) -> int:
        """Requeues runs whose worker stopped heartbeating (crash, redeploy)."""
        cutoff = _now() - timedelta(seconds=self.settings.worker_stale_after_s)
        with self.sessions() as db:
            result = db.execute(
                update(Run)
                .where(Run.status == RunStatus.RUNNING.value, Run.heartbeat_at < cutoff, Run.id.not_in(list(self.active) or [""]))
                .values(status=RunStatus.QUEUED.value)
            )
            db.commit()
            count = int(getattr(result, "rowcount", 0) or 0)
        if count:
            logger.warning("requeued %d stale run(s)", count)
        return count

    def _persist(self, run_id: str, result: CaseResult) -> None:
        with self.sessions() as db:
            db.add(case_to_row(run_id, result))
            try:
                db.flush()
            except IntegrityError:  # already stored by a previous attempt of this run
                db.rollback()
                return
            db.execute(update(Run).where(Run.id == run_id).values(completed_jobs=Run.completed_jobs + 1, heartbeat_at=_now()))
            db.commit()

    def _heartbeat(self, run_id: str) -> bool:
        """Refreshes the heartbeat; returns whether cancellation was requested."""
        with self.sessions() as db:
            db.execute(update(Run).where(Run.id == run_id).values(heartbeat_at=_now()))
            db.commit()
            return bool(db.scalar(select(Run.cancel_requested).where(Run.id == run_id)))

    def _load(self, run_id: str) -> tuple[dict[str, Any], set[tuple[str, str]]]:
        with self.sessions() as db:
            run = db.get(Run, run_id)
            if run is None:
                raise LookupError(run_id)
            done = {(k, m) for k, m in db.execute(select(RunResult.case_key, RunResult.model).where(RunResult.run_id == run_id)).all()}
            return dict(run.plan), done

    def _finish(self, run_id: str, status: RunStatus, error: str | None = None) -> None:
        with self.sessions() as db:
            run = db.get(Run, run_id)
            if run is not None:
                finalize(db, run, status, error)

    # ------------------------------------------------------------ execution

    def _embed_fn(self) -> EmbedFn | None:
        model = self.settings.embeddings_model
        if not model:
            return None

        async def embed(texts: list[str]) -> list[list[float]]:
            client = OpenAICompatibleProvider(model, {}, self.env)
            try:
                return await client.embed(texts, model)
            finally:
                await client.aclose()

        return embed

    async def execute(self, run_id: str) -> None:
        plan, done = await asyncio.to_thread(self._load, run_id)
        targets = [TargetSpec.model_validate(t) for t in plan["targets"]]
        judges = {name: TargetSpec.model_validate(t) for name, t in (plan.get("judges") or {}).items()}
        executor = Executor(
            PromptSpec.model_validate(plan["prompt"]),
            targets,
            RunPolicy.model_validate(plan["policy"]),
            self.provider_factory,
            default_assertions=plan.get("default_assertions") or [],
            judge_targets=judges,
            embed=self._embed_fn(),
        )
        cancelled = False
        last_check = 0.0

        async def should_cancel() -> bool:
            nonlocal cancelled, last_check
            if not cancelled and time.monotonic() - last_check > 0.5:
                last_check = time.monotonic()
                cancelled = await asyncio.to_thread(self._heartbeat, run_id)
            return cancelled

        async def on_result(result: CaseResult) -> None:
            await asyncio.to_thread(self._persist, run_id, result)

        async def heartbeat() -> None:
            nonlocal cancelled
            while True:
                await asyncio.sleep(HEARTBEAT_S)
                cancelled = await asyncio.to_thread(self._heartbeat, run_id) or cancelled

        beat = asyncio.create_task(heartbeat())
        try:
            cases = [CaseSpec.model_validate(c) for c in plan["cases"]]
            await executor.run(cases, on_result=on_result, should_cancel=should_cancel, skip=done)
            cancelled = cancelled or await asyncio.to_thread(self._heartbeat, run_id)
        except Exception as exc:
            logger.exception("run %s failed", run_id)
            beat.cancel()
            await asyncio.to_thread(self._finish, run_id, RunStatus.FAILED, f"{exc.__class__.__name__}: {exc}")
            return
        finally:
            beat.cancel()
        await asyncio.to_thread(self._finish, run_id, RunStatus.CANCELLED if cancelled else RunStatus.COMPLETED)
        logger.info("run %s %s", run_id, "cancelled" if cancelled else "completed")

    async def tick(self) -> int:
        """Starts as many queued runs as there is capacity for. Returns how many were started."""
        for finished in [rid for rid, task in self.active.items() if task.done()]:
            del self.active[finished]
        await asyncio.to_thread(self.recover_stale)
        started = 0
        while len(self.active) < self.settings.worker_max_concurrent_runs:
            run_id = await asyncio.to_thread(self.claim_next)
            if run_id is None:
                break
            self.active[run_id] = asyncio.create_task(self.execute(run_id), name=f"run:{run_id}")
            started += 1
        return started

    async def drain(self) -> None:
        """Processes the queue until it is empty and every claimed run has finished (tests, seeding, CLI)."""
        while True:
            await self.tick()
            if not self.active:
                return
            await asyncio.wait(list(self.active.values()))

    async def run_forever(self, stop: threading.Event) -> None:
        logger.info("worker started (max %d concurrent runs)", self.settings.worker_max_concurrent_runs)
        while not stop.is_set():
            try:
                await self.tick()
            except Exception:
                logger.exception("worker tick failed")
            await asyncio.sleep(self.settings.worker_poll_interval_s)
        if self.active:
            # Leave unfinished runs to be resumed by the next worker (stale recovery).
            for task in self.active.values():
                task.cancel()
            await asyncio.gather(*self.active.values(), return_exceptions=True)


class EmbeddedWorker:
    """Runs a RunWorker on its own thread and event loop, so blocking DB I/O never stalls request handling."""

    def __init__(self, worker: RunWorker) -> None:
        self.worker = worker
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._main, name="promptsuite-worker", daemon=True)

    def _main(self) -> None:
        asyncio.run(self.worker.run_forever(self.stop_event))

    def start(self) -> None:
        self.thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        self.stop_event.set()
        self.thread.join(timeout)


def main() -> None:  # pragma: no cover - process entry point
    from promptsuite.api.db import get_sessionmaker
    from promptsuite.api.logging import configure_logging

    configure_logging()
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    asyncio.run(RunWorker(get_sessionmaker()).run_forever(stop))


if __name__ == "__main__":  # pragma: no cover
    main()
