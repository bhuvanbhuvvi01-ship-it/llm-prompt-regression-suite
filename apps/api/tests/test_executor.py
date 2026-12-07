"""Executor: concurrency limits, retries with backoff, timeouts, cancellation, resume, judges."""

import asyncio
import random

import pytest

from promptsuite.engine.executor import CaseSpec, Executor, PromptSpec, RunPolicy, backoff_delay_s
from promptsuite.engine.pricing import Pricing
from promptsuite.engine.providers.base import CompletionRequest, CompletionResult, ProviderError, TargetSpec
from promptsuite.engine.providers.local import LocalProvider

PROMPT = PromptSpec(system_template="sys", user_template="Q: {{q}}")


class ScriptedProvider:
    """Fails the first `failures` calls per case with the given error, sleeps `delay_s`, tracks concurrency."""

    def __init__(self, failures: int = 0, error: ProviderError | None = None, delay_s: float = 0.0) -> None:
        self.failures = failures
        self.error = error or ProviderError("busy", retryable=True, status_code=503)
        self.delay_s = delay_s
        self.calls: list[CompletionRequest] = []
        self.in_flight = 0
        self.max_in_flight = 0
        self.closed = False

    async def complete(self, request: CompletionRequest) -> CompletionResult:
        self.calls.append(request)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(self.delay_s)
            if request.attempt <= self.failures:
                raise self.error
            return CompletionResult(text=f"answer to {request.messages[-1].content}", prompt_tokens=1000, completion_tokens=500)
        finally:
            self.in_flight -= 1

    async def aclose(self) -> None:
        self.closed = True


def target(name: str = "fake") -> TargetSpec:
    return TargetSpec(name=name, provider="local", provider_model=name, pricing=Pricing(input_per_mtok=1, output_per_mtok=2))


def cases(n: int, assertions: list[dict[str, object]] | None = None) -> list[CaseSpec]:
    return [CaseSpec(key=f"c{i}", name=f"Case {i}", variables={"q": i}, assertions=assertions or []) for i in range(n)]


async def no_sleep(_: float) -> None:
    return None


async def test_concurrency_limit_is_respected() -> None:
    fake = ScriptedProvider(delay_s=0.02)
    ex = Executor(PROMPT, [target()], RunPolicy(concurrency=3), lambda _: fake)
    results = await ex.run(cases(12))
    assert len(results) == 12 and fake.max_in_flight == 3 and ex.stats.max_in_flight == 3
    assert fake.closed


async def test_results_cost_and_order() -> None:
    fake = ScriptedProvider()
    ex = Executor(PROMPT, [target("a"), target("b")], RunPolicy(concurrency=4), lambda _: fake)
    results = await ex.run(cases(2, [{"type": "contains", "value": "answer"}]))
    assert [(r.case_key, r.model) for r in results] == [("c0", "a"), ("c0", "b"), ("c1", "a"), ("c1", "b")]
    # 1000 * $1/M + 500 * $2/M = $0.002
    assert all(r.cost_usd == pytest.approx(0.002) and r.status == "passed" and r.score == 1.0 for r in results)


async def test_retries_transient_errors_with_backoff() -> None:
    fake = ScriptedProvider(failures=2)
    delays: list[float] = []

    async def sleep(s: float) -> None:
        delays.append(s)

    policy = RunPolicy(max_retries=2, retry_base_delay_ms=100, retry_max_delay_ms=1000)
    ex = Executor(PROMPT, [target()], policy, lambda _: fake, sleep=sleep, rng=random.Random(1))
    (result,) = await ex.run(cases(1))
    assert result.status == "passed" and result.attempts == 3 and ex.stats.retries == 2
    assert len(delays) == 2 and 0.05 <= delays[0] <= 0.1 and 0.1 <= delays[1] <= 0.2  # exponential with jitter


async def test_gives_up_after_max_retries() -> None:
    fake = ScriptedProvider(failures=10)
    ex = Executor(PROMPT, [target()], RunPolicy(max_retries=1), lambda _: fake, sleep=no_sleep)
    (result,) = await ex.run(cases(1))
    assert result.status == "error" and result.attempts == 2 and result.error == "busy" and result.score == 0


async def test_non_retryable_errors_fail_fast() -> None:
    fake = ScriptedProvider(failures=1, error=ProviderError("bad request", retryable=False, status_code=400))
    ex = Executor(PROMPT, [target()], RunPolicy(max_retries=3), lambda _: fake, sleep=no_sleep)
    (result,) = await ex.run(cases(1))
    assert result.status == "error" and result.attempts == 1 and len(fake.calls) == 1


async def test_timeouts_are_enforced_and_retried() -> None:
    fake = ScriptedProvider(delay_s=0.5)
    ex = Executor(PROMPT, [target()], RunPolicy(timeout_ms=50, max_retries=1), lambda _: fake, sleep=no_sleep)
    (result,) = await ex.run(cases(1))
    assert result.status == "error" and "timed out after 50 ms" in (result.error or "")
    assert ex.stats.timeouts == 2 and result.attempts == 2


async def test_retry_after_is_honoured_and_capped() -> None:
    policy = RunPolicy(retry_base_delay_ms=100, retry_max_delay_ms=2000)
    rng = random.Random(0)
    assert backoff_delay_s(1, policy, 1.5, rng) == 1.5
    assert backoff_delay_s(1, policy, 30, rng) == 2.0
    assert backoff_delay_s(10, policy, None, rng) <= 2.0


async def test_invalid_case_is_reported_without_calling_the_model() -> None:
    fake = ScriptedProvider()
    ex = Executor(PROMPT, [target()], RunPolicy(), lambda _: fake)
    bad_template = CaseSpec(key="x", name="x", variables={})
    bad_assertion = CaseSpec(key="y", name="y", variables={"q": 1}, assertions=[{"type": "regex", "pattern": "("}])
    results = await ex.run([bad_template, bad_assertion])
    assert [r.status for r in results] == ["error", "error"] and "Missing template variable" in (results[0].error or "")
    assert not fake.calls


async def test_cancellation_stops_new_jobs() -> None:
    fake = ScriptedProvider(delay_s=0.01)
    seen = 0

    async def should_cancel() -> bool:
        nonlocal seen
        seen += 1
        return seen > 3

    ex = Executor(PROMPT, [target()], RunPolicy(concurrency=1), lambda _: fake)
    results = await ex.run(cases(10), should_cancel=should_cancel)
    assert len(results) == 3


async def test_skip_resumes_partial_runs_and_callback_fires() -> None:
    fake = ScriptedProvider()
    got: list[str] = []

    async def on_result(r: object) -> None:
        got.append(r.case_key)  # type: ignore[attr-defined]

    ex = Executor(PROMPT, [target()], RunPolicy(), lambda _: fake)
    results = await ex.run(cases(4), on_result=on_result, skip={("c0", "fake"), ("c2", "fake")})
    assert sorted(r.case_key for r in results) == ["c1", "c3"] and sorted(got) == ["c1", "c3"]


async def test_default_assertions_apply_to_every_case_and_scores_are_weighted() -> None:
    fake = ScriptedProvider()
    ex = Executor(PROMPT, [target()], RunPolicy(), lambda _: fake, default_assertions=[{"type": "latency_ms", "max": 10_000}])
    (r,) = await ex.run(cases(1, [{"type": "contains", "value": "nope", "weight": 3}]))
    assert r.status == "failed" and [a.type for a in r.assertions] == ["latency_ms", "contains"]
    assert r.score == pytest.approx(0.25)  # (1*1 + 0*3) / 4


async def test_llm_judge_uses_judge_target() -> None:
    judge = TargetSpec(
        name="local/rubric-judge", provider="local", provider_model="rubric-judge-v1", config={"behaviour": "rubric-judge", "latency_ms": 0}
    )
    answer = TargetSpec(name="local/echo", provider="local", provider_model="echo-v1", config={"behaviour": "echo", "latency_ms": 0})
    rubric = '- Mentions "Priya"\n- Mentions "24 hours"'
    ex = Executor(
        PromptSpec(user_template="Hi {{name}}, we reply within 24 hours."),
        [answer],
        RunPolicy(),
        lambda spec: LocalProvider(spec.provider_model, spec.config),
        judge_targets={judge.name: judge},
    )
    results = await ex.run(
        [
            CaseSpec(
                key="a",
                name="a",
                variables={"name": "Priya"},
                assertions=[{"type": "llm_judge", "model": judge.name, "rubric": rubric, "threshold": 0.9}],
            ),
            CaseSpec(
                key="b",
                name="b",
                variables={"name": "Tom"},
                assertions=[{"type": "llm_judge", "model": judge.name, "rubric": rubric, "threshold": 0.9}],
            ),
            CaseSpec(
                key="c", name="c", variables={"name": "Tom"}, assertions=[{"type": "llm_judge", "model": "missing", "rubric": rubric}]
            ),
        ]
    )
    assert [r.status for r in results] == ["passed", "failed", "failed"]
    assert results[1].assertions[0].score == 0.5 and "unknown judge model" in results[2].assertions[0].message
