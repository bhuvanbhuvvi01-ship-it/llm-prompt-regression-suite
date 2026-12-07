"""Run lifecycle on the server side: creation (freezing a plan), snapshots, baselines, comparison and gates."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from promptsuite.api.errors import AppError, bad_request, not_found, validation
from promptsuite.api.models import TERMINAL, Run, RunResult, RunStatus, Suite, User
from promptsuite.api.schemas import RunIn
from promptsuite.api.services.prompts import get_version
from promptsuite.api.services.targets import is_available, targets_by_name, to_spec
from promptsuite.engine.assertions import AssertionResult
from promptsuite.engine.executor import CaseSpec, PromptSpec, RunPolicy
from promptsuite.engine.gates import GateConfig, GateResult, evaluate_gates
from promptsuite.engine.regression import Comparison, compare
from promptsuite.engine.results import CaseResult, ModelSummary, RunSnapshot, summarize


def get_suite(db: Session, ref: str) -> Suite:
    suite = db.scalar(select(Suite).where(or_(Suite.id == ref, Suite.slug == ref)))
    if suite is None:
        raise not_found("Suite")
    return suite


def get_run(db: Session, run_id: str) -> Run:
    run = db.get(Run, run_id)
    if run is None:
        raise not_found("Run")
    return run


def judge_models(assertions: list[dict[str, Any]]) -> set[str]:
    return {str(a["model"]) for a in assertions if a.get("type") == "llm_judge" and a.get("model")}


def create_run(db: Session, suite: Suite, body: RunIn, user: User | None, *, max_cases: int = 2000) -> Run:
    models = list(dict.fromkeys(body.models or suite.default_models))
    if not models:
        raise bad_request("No models selected and the suite has no default models")
    cases = [c for c in suite.cases if c.enabled]
    if not cases:
        raise bad_request("The suite has no enabled test cases")
    if len(cases) * len(models) > max_cases:
        raise bad_request(f"A run is limited to {max_cases} case × model executions")
    all_assertions = list(suite.default_assertions) + [a for c in cases for a in c.assertions]
    judges = judge_models(all_assertions)
    found = targets_by_name(db, sorted(set(models) | judges))
    for name in [*models, *sorted(judges)]:
        target = found.get(name)
        if target is None:
            raise validation(f"Unknown model target '{name}'", "models")
        if not target.enabled:
            raise validation(f"Model target '{name}' is disabled", "models")
        if not is_available(target):
            raise validation(
                f"Model target '{name}' is not configured: set its provider's API key/base URL in the server environment", "models"
            )
    version = get_version(suite.prompt, body.prompt_version or suite.prompt_version)
    plan = {
        "suite_slug": suite.slug,
        "prompt": PromptSpec(
            system_template=version.system_template,
            user_template=version.user_template,
            temperature=version.temperature,
            max_tokens=version.max_tokens,
        ).model_dump(mode="json"),
        "cases": [CaseSpec(key=c.key, name=c.name, variables=c.variables, assertions=c.assertions).model_dump(mode="json") for c in cases],
        "default_assertions": list(suite.default_assertions),
        "policy": RunPolicy(concurrency=suite.concurrency, timeout_ms=suite.timeout_ms, max_retries=suite.max_retries).model_dump(
            mode="json"
        ),
        "targets": [to_spec(found[m]).model_dump(mode="json") for m in models],
        "judges": {name: to_spec(found[name]).model_dump(mode="json") for name in sorted(judges)},
        "gate": dict(suite.gate),
    }
    run = Run(
        suite_id=suite.id,
        prompt_version_id=version.id,
        prompt_version=version.version,
        status=RunStatus.QUEUED.value,
        models=models,
        plan=plan,
        label=body.label,
        source=body.source,
        git_ref=body.git_ref,
        git_sha=body.git_sha,
        triggered_by=user.id if user else None,
        total_jobs=len(cases) * len(models),
    )
    db.add(run)
    db.commit()
    return run


def row_to_case(row: RunResult) -> CaseResult:
    return CaseResult(
        case_key=row.case_key,
        case_name=row.case_name,
        model=row.model,
        status=row.status,
        output=row.output,
        score=row.score,
        assertions=[AssertionResult.model_validate(a) for a in row.assertions],
        latency_ms=row.latency_ms,
        prompt_tokens=row.prompt_tokens,
        completion_tokens=row.completion_tokens,
        cost_usd=float(row.cost_usd),
        attempts=row.attempts,
        error=row.error,
        finish_reason=row.finish_reason,
        usage_estimated=row.usage_estimated,
    )


def case_to_row(run_id: str, result: CaseResult) -> RunResult:
    return RunResult(
        run_id=run_id,
        case_key=result.case_key,
        case_name=result.case_name,
        model=result.model,
        status=result.status,
        output=result.output,
        score=result.score,
        assertions=[a.model_dump(mode="json") for a in result.assertions],
        latency_ms=result.latency_ms,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        cost_usd=Decimal(str(result.cost_usd)),
        attempts=result.attempts,
        error=result.error,
        finish_reason=result.finish_reason,
        usage_estimated=result.usage_estimated,
    )


def results_for(db: Session, run: Run) -> list[RunResult]:
    rows = list(db.scalars(select(RunResult).where(RunResult.run_id == run.id)).all())
    order = {c["key"]: i for i, c in enumerate(run.plan.get("cases", []))}
    models = {m: i for i, m in enumerate(run.models)}
    rows.sort(key=lambda r: (order.get(r.case_key, 10**6), models.get(r.model, 10**6), r.case_key))
    return rows


def snapshot(db: Session, run: Run) -> RunSnapshot:
    return RunSnapshot(
        run_id=run.id,
        suite=str(run.plan.get("suite_slug", run.suite_id)),
        prompt_version=run.prompt_version,
        models=list(run.models),
        results=[row_to_case(r) for r in results_for(db, run)],
        created_at=run.created_at.isoformat(),
    )


def resolve_baseline(db: Session, run: Run, baseline: str | None) -> Run | None:
    """`baseline`: None/"pinned" = the suite's pinned baseline, "none" = no comparison, otherwise a run id."""
    if baseline == "none":
        return None
    if baseline in (None, "", "pinned"):
        suite = db.get(Suite, run.suite_id)
        if suite is None or suite.baseline_run_id is None or suite.baseline_run_id == run.id:
            return None
        base = db.get(Run, suite.baseline_run_id)
    else:
        base = db.get(Run, baseline)
        if base is None:
            raise not_found("Baseline run")
        if base.suite_id != run.suite_id:
            raise bad_request("The baseline must be a run of the same suite")
    if base is None or base.status != RunStatus.COMPLETED.value:
        return None
    return base


class Evaluation:
    def __init__(self, summaries: list[ModelSummary], comparison: Comparison | None, gate: GateResult, baseline: Run | None) -> None:
        self.summaries = summaries
        self.comparison = comparison
        self.gate = gate
        self.baseline = baseline


def evaluate_run(db: Session, run: Run, baseline: str | None = None, gate_config: dict[str, Any] | None = None) -> Evaluation:
    snap = snapshot(db, run)
    base_run = resolve_baseline(db, run, baseline)
    comparison = compare(snapshot(db, base_run), snap) if base_run else None
    summaries = summarize(snap.results, snap.models)
    if gate_config is None:
        suite = db.get(Suite, run.suite_id)
        gate_config = suite.gate if suite else {}
    gate = evaluate_gates(summaries, comparison, GateConfig.model_validate(gate_config or {}))
    return Evaluation(summaries, comparison, gate, base_run)


def finalize(db: Session, run: Run, status: RunStatus, error: str | None = None) -> None:
    """Stores per-model summaries and the gate verdict against the baseline pinned at completion time."""
    evaluation = evaluate_run(db, run)
    run.summary = {
        "models": [s.model_dump(mode="json") for s in evaluation.summaries],
        "gate": evaluation.gate.model_dump(mode="json"),
        "baseline_run_id": evaluation.baseline.id if evaluation.baseline else None,
        "newly_failing": evaluation.comparison.newly_failing if evaluation.comparison else None,
    }
    run.status = status.value
    run.error = error
    run.finished_at = datetime.now(UTC)
    db.commit()


def request_cancel(db: Session, run: Run) -> Run:
    if run.status in [s.value for s in TERMINAL]:
        raise AppError(409, "CONFLICT", f"Run is already {run.status}")
    if run.status == RunStatus.QUEUED.value:
        run.status = RunStatus.CANCELLED.value
        run.finished_at = datetime.now(UTC)
        run.summary = {"models": [], "gate": None, "baseline_run_id": None, "newly_failing": None}
    run.cancel_requested = True
    db.commit()
    return run
