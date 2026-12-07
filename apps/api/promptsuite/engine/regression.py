"""Regression detection: compares a candidate run against a pinned baseline run.

Cases are matched by case key. Models are paired by name; a candidate model that the baseline did
not run (e.g. `classifier-v2` against a `classifier-v1` baseline) is compared against the
baseline's primary (first) model, which is exactly the "model upgrade" question.
"""

from typing import Literal

from pydantic import BaseModel

from promptsuite.engine.results import CaseResult, ModelSummary, RunSnapshot, summarize

Change = Literal["newly_failing", "newly_passing", "still_failing", "still_passing", "new_case", "removed_case"]


class CaseDelta(BaseModel):
    case_key: str
    case_name: str
    model: str
    baseline_model: str
    change: Change
    baseline_status: str | None
    candidate_status: str | None
    baseline_score: float | None
    candidate_score: float | None
    score_delta: float | None
    latency_delta_ms: float | None
    cost_delta_usd: float | None


class MetricDelta(BaseModel):
    baseline: float | None
    candidate: float | None
    delta: float | None
    delta_pct: float | None


class ModelDelta(BaseModel):
    model: str
    baseline_model: str
    pass_rate: MetricDelta
    avg_score: MetricDelta
    latency_p50_ms: MetricDelta
    latency_p95_ms: MetricDelta
    cost_usd: MetricDelta
    total_tokens: MetricDelta
    newly_failing: int
    newly_passing: int


class Comparison(BaseModel):
    baseline_run_id: str | None
    candidate_run_id: str | None
    models: list[ModelDelta]
    cases: list[CaseDelta]
    newly_failing: int
    newly_passing: int
    has_regressions: bool


def metric_delta(baseline: float | None, candidate: float | None) -> MetricDelta:
    if baseline is None or candidate is None:
        return MetricDelta(baseline=baseline, candidate=candidate, delta=None, delta_pct=None)
    delta = candidate - baseline
    pct = None if baseline == 0 else round(delta / abs(baseline) * 100, 2)
    return MetricDelta(baseline=baseline, candidate=candidate, delta=round(delta, 8), delta_pct=pct)


def pair_models(baseline_models: list[str], candidate_models: list[str]) -> dict[str, str]:
    if not baseline_models:
        return {}
    return {m: (m if m in baseline_models else baseline_models[0]) for m in candidate_models}


def _ok(status: str | None) -> bool:
    return status == "passed"


def _diff(a: float | None, b: float | None, digits: int) -> float | None:
    return None if a is None or b is None else round(b - a, digits)


def compare(baseline: RunSnapshot, candidate: RunSnapshot) -> Comparison:
    pairs = pair_models(baseline.models, candidate.models)
    base_index: dict[tuple[str, str], CaseResult] = {(r.model, r.case_key): r for r in baseline.results}
    base_summaries = {s.model: s for s in summarize(baseline.results, baseline.models)}
    cand_summaries = {s.model: s for s in summarize(candidate.results, candidate.models)}
    cases: list[CaseDelta] = []
    model_deltas: list[ModelDelta] = []
    for model, base_model in pairs.items():
        cand_results = [r for r in candidate.results if r.model == model]
        seen: set[str] = set()
        for r in cand_results:
            seen.add(r.case_key)
            b = base_index.get((base_model, r.case_key))
            if b is None:
                change: Change = "new_case"
            elif _ok(b.status) and not _ok(r.status):
                change = "newly_failing"
            elif not _ok(b.status) and _ok(r.status):
                change = "newly_passing"
            else:
                change = "still_passing" if _ok(r.status) else "still_failing"
            cases.append(
                CaseDelta(
                    case_key=r.case_key,
                    case_name=r.case_name,
                    model=model,
                    baseline_model=base_model,
                    change=change,
                    baseline_status=b.status if b else None,
                    candidate_status=r.status,
                    baseline_score=b.score if b else None,
                    candidate_score=r.score,
                    score_delta=_diff(b.score if b else None, r.score, 4),
                    latency_delta_ms=_diff(b.latency_ms if b else None, r.latency_ms, 2),
                    cost_delta_usd=_diff(b.cost_usd if b else None, r.cost_usd, 8),
                )
            )
        for b in baseline.results:
            if b.model == base_model and b.case_key not in seen:
                cases.append(
                    CaseDelta(
                        case_key=b.case_key,
                        case_name=b.case_name,
                        model=model,
                        baseline_model=base_model,
                        change="removed_case",
                        baseline_status=b.status,
                        candidate_status=None,
                        baseline_score=b.score,
                        candidate_score=None,
                        score_delta=None,
                        latency_delta_ms=None,
                        cost_delta_usd=None,
                    )
                )
        bs: ModelSummary | None = base_summaries.get(base_model)
        cs = cand_summaries.get(model)
        mine = [c for c in cases if c.model == model]
        model_deltas.append(
            ModelDelta(
                model=model,
                baseline_model=base_model,
                pass_rate=metric_delta(bs.pass_rate if bs else None, cs.pass_rate if cs else None),
                avg_score=metric_delta(bs.avg_score if bs else None, cs.avg_score if cs else None),
                latency_p50_ms=metric_delta(bs.latency_p50_ms if bs else None, cs.latency_p50_ms if cs else None),
                latency_p95_ms=metric_delta(bs.latency_p95_ms if bs else None, cs.latency_p95_ms if cs else None),
                cost_usd=metric_delta(bs.cost_usd if bs else None, cs.cost_usd if cs else None),
                total_tokens=metric_delta(
                    float(bs.prompt_tokens + bs.completion_tokens) if bs else None,
                    float(cs.prompt_tokens + cs.completion_tokens) if cs else None,
                ),
                newly_failing=sum(1 for c in mine if c.change == "newly_failing"),
                newly_passing=sum(1 for c in mine if c.change == "newly_passing"),
            )
        )
    newly_failing = sum(1 for c in cases if c.change == "newly_failing")
    return Comparison(
        baseline_run_id=baseline.run_id,
        candidate_run_id=candidate.run_id,
        models=model_deltas,
        cases=cases,
        newly_failing=newly_failing,
        newly_passing=sum(1 for c in cases if c.change == "newly_passing"),
        has_regressions=newly_failing > 0 or any((m.avg_score.delta or 0) < 0 for m in model_deltas),
    )
