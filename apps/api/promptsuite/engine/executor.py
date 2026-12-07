"""Executes a suite: every case against every model target, with a concurrency limit, per-call
timeouts and retries with exponential backoff (honouring Retry-After)."""

import asyncio
import random
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

from promptsuite.engine import assertions as asr
from promptsuite.engine.pricing import cost_usd
from promptsuite.engine.providers.base import CompletionRequest, CompletionResult, Provider, ProviderError, TargetSpec
from promptsuite.engine.results import CaseResult
from promptsuite.engine.templating import Message, TemplateError, render_messages


class CaseSpec(BaseModel):
    key: str
    name: str
    variables: dict[str, Any] = Field(default_factory=dict)
    assertions: list[dict[str, Any]] = Field(default_factory=list)


class RunPolicy(BaseModel):
    concurrency: int = Field(default=4, ge=1, le=64)
    timeout_ms: int = Field(default=30_000, ge=10, le=600_000)
    max_retries: int = Field(default=2, ge=0, le=10)
    retry_base_delay_ms: int = Field(default=250, ge=0, le=60_000)
    retry_max_delay_ms: int = Field(default=8_000, ge=0, le=120_000)


class PromptSpec(BaseModel):
    system_template: str | None = None
    user_template: str
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1)


ProviderFactory = Callable[[TargetSpec], Provider]
ResultCallback = Callable[[CaseResult], Awaitable[None]]
CancelCheck = Callable[[], Awaitable[bool]]
Sleep = Callable[[float], Awaitable[None]]


@dataclass
class ExecutionStats:
    calls: int = 0
    retries: int = 0
    timeouts: int = 0
    max_in_flight: int = 0
    _in_flight: int = field(default=0, repr=False)


def backoff_delay_s(attempt: int, policy: RunPolicy, retry_after_s: float | None, rng: random.Random) -> float:
    """Delay before retry number `attempt` (1-based): Retry-After wins, else capped exponential with jitter."""
    if retry_after_s is not None:
        return min(retry_after_s, policy.retry_max_delay_ms / 1000) if policy.retry_max_delay_ms else retry_after_s
    base = policy.retry_base_delay_ms / 1000 * (2 ** (attempt - 1))
    capped = min(base, policy.retry_max_delay_ms / 1000)
    return float(capped * (0.5 + rng.random() / 2))


class Executor:
    def __init__(
        self,
        prompt: PromptSpec,
        targets: Sequence[TargetSpec],
        policy: RunPolicy,
        provider_factory: ProviderFactory,
        *,
        default_assertions: list[dict[str, Any]] | None = None,
        judge_targets: dict[str, TargetSpec] | None = None,
        embed: asr.EmbedFn | None = None,
        sleep: Sleep = asyncio.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self.prompt = prompt
        self.targets = list(targets)
        self.policy = policy
        self.provider_factory = provider_factory
        self.default_assertions = default_assertions or []
        self.judge_targets = judge_targets or {}
        self.embed = embed
        self.sleep = sleep
        self.rng = rng or random.Random()
        self.stats = ExecutionStats()
        self._providers: dict[str, Provider] = {}

    def _provider(self, target: TargetSpec) -> Provider:
        if target.name not in self._providers:
            self._providers[target.name] = self.provider_factory(target)
        return self._providers[target.name]

    async def call_with_retries(
        self, target: TargetSpec, messages: list[Message], temperature: float | None, max_tokens: int | None
    ) -> tuple[CompletionResult, float, int]:
        """Returns (result, latency of the successful attempt in ms, attempts used)."""
        provider = self._provider(target)
        attempts = self.policy.max_retries + 1
        last: ProviderError | None = None
        for attempt in range(1, attempts + 1):
            request = CompletionRequest(
                model=target.provider_model, messages=messages, temperature=temperature, max_tokens=max_tokens, attempt=attempt
            )
            self.stats.calls += 1
            started = time.perf_counter()
            try:
                result = await asyncio.wait_for(provider.complete(request), timeout=self.policy.timeout_ms / 1000)
                return result, (time.perf_counter() - started) * 1000, attempt
            except TimeoutError:
                self.stats.timeouts += 1
                last = ProviderError(f"timed out after {self.policy.timeout_ms} ms", retryable=True, kind="timeout")
            except ProviderError as exc:
                last = exc
            if not last.retryable or attempt == attempts:
                break
            self.stats.retries += 1
            await self.sleep(backoff_delay_s(attempt, self.policy, last.retry_after_s, self.rng))
        if last is None:  # pragma: no cover - the loop always runs at least once
            raise RuntimeError("no attempt was made")
        last.attempts = attempt
        raise last

    async def _judge(self, model: str, rubric: str, output: str) -> float:
        target = self.judge_targets.get(model) or next((t for t in self.targets if t.name == model), None)
        if target is None:
            raise ValueError(f"unknown judge model '{model}'")
        system, user = asr.judge_messages(rubric, output)
        result, _, _ = await self.call_with_retries(
            target, [Message(role="system", content=system), Message(role="user", content=user)], 0.0, 300
        )
        return asr.parse_judge_score(result.text)

    async def run_one(self, case: CaseSpec, target: TargetSpec) -> CaseResult:
        base = {"case_key": case.key, "case_name": case.name, "model": target.name}
        try:
            specs = asr.parse_assertions(self.default_assertions + case.assertions)
            messages = render_messages(self.prompt.system_template, self.prompt.user_template, case.variables)
        except (TemplateError, ValueError) as exc:
            return CaseResult(**base, status="error", error=f"Invalid test case: {exc}")
        try:
            completion, latency_ms, attempts = await self.call_with_retries(
                target, messages, self.prompt.temperature, self.prompt.max_tokens
            )
        except ProviderError as exc:
            return CaseResult(**base, status="error", error=exc.message, attempts=exc.attempts)
        cost = float(cost_usd(target.pricing, completion.prompt_tokens, completion.completion_tokens))
        metrics = asr.OutputMetrics(
            latency_ms=latency_ms, prompt_tokens=completion.prompt_tokens, completion_tokens=completion.completion_tokens, cost_usd=cost
        )
        results = [await asr.evaluate(spec, completion.text, metrics, judge=self._judge, embed=self.embed) for spec in specs]
        weight = sum(r.weight for r in results)
        score = sum(r.score * r.weight for r in results) / weight if weight else 1.0
        return CaseResult(
            **base,
            status="passed" if all(r.passed for r in results) else "failed",
            output=completion.text,
            score=round(score, 4),
            assertions=results,
            latency_ms=round(latency_ms, 2),
            prompt_tokens=completion.prompt_tokens,
            completion_tokens=completion.completion_tokens,
            cost_usd=cost,
            attempts=attempts,
            finish_reason=completion.finish_reason,
            usage_estimated=completion.usage_estimated,
        )

    async def run(
        self,
        cases: Sequence[CaseSpec],
        on_result: ResultCallback | None = None,
        should_cancel: CancelCheck | None = None,
        skip: set[tuple[str, str]] | None = None,
    ) -> list[CaseResult]:
        """Runs every (case, target) pair not in `skip` ((case key, target name) pairs already done,
        used when resuming an interrupted run). Results are returned in case-then-target order."""
        semaphore = asyncio.Semaphore(self.policy.concurrency)
        done = skip or set()
        jobs = [(case, target) for case in cases for target in self.targets if (case.key, target.name) not in done]
        results: list[CaseResult | None] = [None] * len(jobs)
        cancelled = False

        async def worker(index: int, case: CaseSpec, target: TargetSpec) -> None:
            nonlocal cancelled
            async with semaphore:
                if cancelled or (should_cancel is not None and await should_cancel()):
                    cancelled = True
                    return
                self.stats._in_flight += 1
                self.stats.max_in_flight = max(self.stats.max_in_flight, self.stats._in_flight)
                try:
                    result = await self.run_one(case, target)
                finally:
                    self.stats._in_flight -= 1
                results[index] = result
                if on_result is not None:
                    await on_result(result)

        try:
            await asyncio.gather(*(worker(i, c, t) for i, (c, t) in enumerate(jobs)))
        finally:
            await self.aclose()
        return [r for r in results if r is not None]

    async def aclose(self) -> None:
        providers, self._providers = list(self._providers.values()), {}
        for p in providers:
            await p.aclose()
