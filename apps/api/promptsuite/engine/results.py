"""Result shapes shared by the executor, the regression engine, gates, reports and the API."""

from typing import Literal

from pydantic import BaseModel, Field

from promptsuite.engine.assertions import AssertionResult

CaseStatus = Literal["passed", "failed", "error"]


class CaseResult(BaseModel):
    case_key: str
    case_name: str
    model: str
    status: CaseStatus
    output: str | None = None
    score: float = Field(default=0.0, ge=0, le=1)
    assertions: list[AssertionResult] = Field(default_factory=list)
    latency_ms: float | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    attempts: int = 0
    error: str | None = None
    finish_reason: str | None = None
    usage_estimated: bool = False


class ModelSummary(BaseModel):
    model: str
    total: int
    passed: int
    failed: int
    errors: int
    pass_rate: float
    avg_score: float
    latency_p50_ms: float | None
    latency_p95_ms: float | None
    latency_avg_ms: float | None
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float


class RunSnapshot(BaseModel):
    """A portable record of a run: what the CLI writes as a baseline file and what the API compares."""

    run_id: str | None = None
    suite: str
    prompt_version: int | None = None
    models: list[str]
    results: list[CaseResult]
    created_at: str | None = None


def percentile(values: list[float], pct: float) -> float | None:
    """Linear-interpolated percentile (same definition as numpy's default)."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * pct / 100
    lo = int(rank)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (rank - lo)


def summarize_model(model: str, results: list[CaseResult]) -> ModelSummary:
    latencies = [r.latency_ms for r in results if r.latency_ms is not None]
    total = len(results)
    passed = sum(1 for r in results if r.status == "passed")
    return ModelSummary(
        model=model,
        total=total,
        passed=passed,
        failed=sum(1 for r in results if r.status == "failed"),
        errors=sum(1 for r in results if r.status == "error"),
        pass_rate=round(passed / total, 4) if total else 0.0,
        avg_score=round(sum(r.score for r in results) / total, 4) if total else 0.0,
        latency_p50_ms=_round(percentile(latencies, 50)),
        latency_p95_ms=_round(percentile(latencies, 95)),
        latency_avg_ms=_round(sum(latencies) / len(latencies)) if latencies else None,
        prompt_tokens=sum(r.prompt_tokens for r in results),
        completion_tokens=sum(r.completion_tokens for r in results),
        cost_usd=round(sum(r.cost_usd for r in results), 8),
    )


def _round(v: float | None) -> float | None:
    return None if v is None else round(v, 2)


def summarize(results: list[CaseResult], models: list[str] | None = None) -> list[ModelSummary]:
    order = list(models or [])
    for r in results:
        if r.model not in order:
            order.append(r.model)
    return [summarize_model(m, [r for r in results if r.model == m]) for m in order]
