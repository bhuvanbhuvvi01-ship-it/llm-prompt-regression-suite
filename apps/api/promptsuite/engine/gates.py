"""CI gates: thresholds a run must meet. A failing gate makes `promptsuite run --gate` exit 1."""

from typing import Literal

from pydantic import BaseModel, Field

from promptsuite.engine.regression import Comparison
from promptsuite.engine.results import ModelSummary


class GateConfig(BaseModel):
    min_pass_rate: float | None = Field(default=0.9, ge=0, le=1)
    max_error_rate: float | None = Field(default=0.1, ge=0, le=1)
    max_new_failures: int | None = Field(default=0, ge=0)
    max_score_drop: float | None = Field(default=0.05, ge=0, le=1)
    max_latency_p95_increase_pct: float | None = Field(default=50.0, ge=0)
    max_cost_increase_pct: float | None = Field(default=25.0, ge=0)
    # When true, a run without a baseline to compare against fails the gate instead of skipping regression checks.
    require_baseline: bool = False


Status = Literal["pass", "fail", "skip"]


class GateCheck(BaseModel):
    name: str
    model: str | None
    status: Status
    actual: float | None
    threshold: float | None
    message: str


class GateResult(BaseModel):
    passed: bool
    checks: list[GateCheck]

    @property
    def failures(self) -> list[GateCheck]:
        return [c for c in self.checks if c.status == "fail"]


def _pct(v: float) -> str:
    return f"{v * 100:.1f}%"


def evaluate_gates(summaries: list[ModelSummary], comparison: Comparison | None, config: GateConfig) -> GateResult:
    checks: list[GateCheck] = []
    by_model = {m.model: m for m in comparison.models} if comparison else {}
    for s in summaries:
        if config.min_pass_rate is not None:
            ok = s.pass_rate >= config.min_pass_rate
            checks.append(
                GateCheck(
                    name="min_pass_rate",
                    model=s.model,
                    status="pass" if ok else "fail",
                    actual=s.pass_rate,
                    threshold=config.min_pass_rate,
                    message=f"pass rate {_pct(s.pass_rate)} {'≥' if ok else '<'} {_pct(config.min_pass_rate)}",
                )
            )
        if config.max_error_rate is not None:
            rate = s.errors / s.total if s.total else 0.0
            ok = rate <= config.max_error_rate
            checks.append(
                GateCheck(
                    name="max_error_rate",
                    model=s.model,
                    status="pass" if ok else "fail",
                    actual=round(rate, 4),
                    threshold=config.max_error_rate,
                    message=f"error rate {_pct(rate)} {'≤' if ok else '>'} {_pct(config.max_error_rate)}",
                )
            )
        delta = by_model.get(s.model)
        regression_checks = (
            ("max_new_failures", config.max_new_failures),
            ("max_score_drop", config.max_score_drop),
            ("max_latency_p95_increase_pct", config.max_latency_p95_increase_pct),
            ("max_cost_increase_pct", config.max_cost_increase_pct),
        )
        for name, threshold in regression_checks:
            if threshold is None:
                continue
            if delta is None:
                status: Status = "fail" if config.require_baseline else "skip"
                checks.append(
                    GateCheck(
                        name=name, model=s.model, status=status, actual=None, threshold=threshold, message="no baseline to compare against"
                    )
                )
                continue
            if name == "max_new_failures":
                actual: float | None = float(delta.newly_failing)
                ok = delta.newly_failing <= threshold
                msg = f"{delta.newly_failing} newly failing case(s) vs {delta.baseline_model} (allowed {int(threshold)})"
            elif name == "max_score_drop":
                drop = -(delta.avg_score.delta or 0.0)
                actual = round(max(drop, 0.0), 4)
                ok = drop <= threshold
                msg = f"average score {'dropped' if drop > 0 else 'changed'} by {abs(drop):.3f} (allowed drop {threshold:g})"
            else:
                metric = delta.latency_p95_ms if name == "max_latency_p95_increase_pct" else delta.cost_usd
                label = "p95 latency" if name == "max_latency_p95_increase_pct" else "cost"
                if metric.delta_pct is None:
                    checks.append(
                        GateCheck(
                            name=name, model=s.model, status="skip", actual=None, threshold=threshold, message=f"{label} not comparable"
                        )
                    )
                    continue
                actual = metric.delta_pct
                ok = metric.delta_pct <= threshold
                msg = f"{label} {metric.delta_pct:+.1f}% vs baseline (allowed +{threshold:g}%)"
            checks.append(
                GateCheck(name=name, model=s.model, status="pass" if ok else "fail", actual=actual, threshold=threshold, message=msg)
            )
    return GateResult(passed=not any(c.status == "fail" for c in checks), checks=checks)
