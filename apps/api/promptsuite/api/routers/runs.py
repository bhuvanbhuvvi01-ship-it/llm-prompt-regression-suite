from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select

from promptsuite.api.config import get_settings
from promptsuite.api.deps import DbSession, Editor, Viewer
from promptsuite.api.errors import not_found
from promptsuite.api.models import Run, RunResult, Suite, User
from promptsuite.api.ratelimit import rate_limit
from promptsuite.api.schemas import RunIn
from promptsuite.api.services.common import camelize, paged
from promptsuite.api.services.runs import (
    create_run,
    evaluate_run,
    get_run,
    get_suite,
    request_cancel,
    resolve_baseline,
    results_for,
    row_to_case,
    snapshot,
)
from promptsuite.engine.diffing import word_diff
from promptsuite.engine.regression import pair_models
from promptsuite.engine.reports import junit_xml, markdown_summary

router = APIRouter(tags=["runs"])
run_limit = Depends(rate_limit("runs", lambda: get_settings().run_rate_limit_per_minute))


def run_out(db: DbSession, run: Run) -> dict[str, Any]:
    suite = db.get(Suite, run.suite_id)
    user = db.get(User, run.triggered_by) if run.triggered_by else None
    models = run.summary.get("models") or []
    total = sum(m["total"] for m in models)
    passed = sum(m["passed"] for m in models)
    duration = (run.finished_at - run.started_at).total_seconds() * 1000 if run.finished_at and run.started_at else None
    return {
        "id": run.id,
        "suite": {"id": run.suite_id, "slug": suite.slug if suite else None, "name": suite.name if suite else None},
        "promptVersion": run.prompt_version,
        "status": run.status,
        "models": run.models,
        "label": run.label,
        "source": run.source,
        "gitRef": run.git_ref,
        "gitSha": run.git_sha,
        "triggeredBy": user.name if user else None,
        "totalJobs": run.total_jobs,
        "completedJobs": run.completed_jobs,
        "passRate": round(passed / total, 4) if total else None,
        "summary": camelize(run.summary or {}),
        "isBaseline": bool(suite and suite.baseline_run_id == run.id),
        "error": run.error,
        "cancelRequested": run.cancel_requested,
        "createdAt": run.created_at.isoformat(),
        "startedAt": run.started_at.isoformat() if run.started_at else None,
        "finishedAt": run.finished_at.isoformat() if run.finished_at else None,
        "durationMs": round(duration) if duration is not None else None,
    }


@router.post("/suites/{ref}/runs", status_code=202, dependencies=[run_limit])
def start_run(ref: str, body: RunIn, user: Editor, db: DbSession) -> dict[str, Any]:
    """Queues a run. The worker picks it up within a second; poll GET /runs/{id} for progress."""
    run = create_run(db, get_suite(db, ref), body, user, max_cases=get_settings().max_cases_per_run)
    return {"run": run_out(db, run)}


@router.get("/runs")
def list_runs(
    _: Viewer,
    db: DbSession,
    suite: str | None = None,
    status: str | None = Query(default=None, pattern="^(queued|running|completed|failed|cancelled)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100, alias="pageSize"),
) -> dict[str, Any]:
    query = select(Run)
    if suite:
        query = query.where(Run.suite_id == get_suite(db, suite).id)
    if status:
        query = query.where(Run.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(Run.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return paged([run_out(db, r) for r in rows], page, page_size, total)


@router.get("/runs/{run_id}")
def get_one(run_id: str, _: Viewer, db: DbSession) -> dict[str, Any]:
    return {"run": run_out(db, get_run(db, run_id))}


@router.post("/runs/{run_id}/cancel")
def cancel(run_id: str, _: Editor, db: DbSession) -> dict[str, Any]:
    return {"run": run_out(db, request_cancel(db, get_run(db, run_id)))}


@router.get("/runs/{run_id}/results")
def results(
    run_id: str,
    _: Viewer,
    db: DbSession,
    model: str | None = None,
    status: str | None = Query(default=None, pattern="^(passed|failed|error)$"),
) -> dict[str, Any]:
    rows = [
        r for r in results_for(db, get_run(db, run_id)) if (model is None or r.model == model) and (status is None or r.status == status)
    ]
    return {"data": [{"id": r.id, **camelize(row_to_case(r))} for r in rows]}


@router.get("/runs/{run_id}/evaluation")
def evaluation(run_id: str, _: Viewer, db: DbSession, baseline: str | None = None) -> dict[str, Any]:
    """Per-model summaries, regression comparison against the baseline and the gate verdict (current suite thresholds)."""
    run = get_run(db, run_id)
    ev = evaluate_run(db, run, baseline)
    return {
        "summaries": camelize(ev.summaries),
        "comparison": camelize(ev.comparison) if ev.comparison else None,
        "gate": camelize(ev.gate),
        "baseline": run_out(db, ev.baseline) if ev.baseline else None,
    }


@router.get("/runs/{run_id}/cases/{case_key}")
def case_detail(run_id: str, case_key: str, _: Viewer, db: DbSession, baseline: str | None = None) -> dict[str, Any]:
    """All outputs for one case (this run and the baseline) with word-level diffs between them."""
    run = get_run(db, run_id)
    rows = db.scalars(select(RunResult).where(RunResult.run_id == run.id, RunResult.case_key == case_key)).all()
    if not rows:
        raise not_found("Case result")
    current = sorted((row_to_case(r) for r in rows), key=lambda r: run.models.index(r.model) if r.model in run.models else 99)
    base_run = resolve_baseline(db, run, baseline)
    base_results = []
    if base_run is not None:
        base_rows = db.scalars(select(RunResult).where(RunResult.run_id == base_run.id, RunResult.case_key == case_key)).all()
        base_results = [row_to_case(r) for r in base_rows]
    diffs = []
    first = current[0]
    for other in current[1:]:
        diffs.append(
            {
                "kind": "model",
                "left": {"runId": run.id, "model": first.model},
                "right": {"runId": run.id, "model": other.model},
                **camelize(word_diff(first.output or "", other.output or "")),
            }
        )
    if base_run is not None:
        pairs = pair_models(list(base_run.models), [r.model for r in current])
        by_model = {r.model: r for r in base_results}
        for r in current:
            b = by_model.get(pairs.get(r.model, ""))
            if b is not None:
                diffs.append(
                    {
                        "kind": "baseline",
                        "left": {"runId": base_run.id, "model": b.model},
                        "right": {"runId": run.id, "model": r.model},
                        **camelize(word_diff(b.output or "", r.output or "")),
                    }
                )
    case_plan = next((c for c in run.plan.get("cases", []) if c["key"] == case_key), None)
    return {
        "caseKey": case_key,
        "caseName": first.case_name,
        "variables": case_plan["variables"] if case_plan else {},
        "results": camelize(current),
        "baselineRunId": base_run.id if base_run else None,
        "baselineResults": camelize(base_results),
        "diffs": diffs,
    }


@router.get("/runs/{run_id}/snapshot")
def run_snapshot(run_id: str, _: Viewer, db: DbSession) -> dict[str, Any]:
    """Portable snapshot (snake_case, the same format as the CLI's baseline files)."""
    return snapshot(db, get_run(db, run_id)).model_dump(mode="json")


@router.get("/runs/{run_id}/report.md")
def report_markdown(run_id: str, _: Viewer, db: DbSession, baseline: str | None = None) -> Response:
    run = get_run(db, run_id)
    ev = evaluate_run(db, run, baseline)
    return Response(markdown_summary(snapshot(db, run), ev.gate, ev.comparison), media_type="text/markdown; charset=utf-8")


@router.get("/runs/{run_id}/report.xml")
def report_junit(run_id: str, _: Viewer, db: DbSession, baseline: str | None = None) -> Response:
    run = get_run(db, run_id)
    ev = evaluate_run(db, run, baseline)
    return Response(junit_xml(snapshot(db, run), ev.gate), media_type="application/xml")
