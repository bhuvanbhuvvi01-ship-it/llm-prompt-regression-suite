from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from promptsuite.api.deps import Admin, DbSession, Editor, Viewer
from promptsuite.api.errors import bad_request, conflict, not_found, validation
from promptsuite.api.models import Run, RunStatus, Suite, TestCase
from promptsuite.api.schemas import BaselineIn, CaseIn, CaseOut, CasePatch, SuiteIn, SuitePatch
from promptsuite.api.services.common import camelize
from promptsuite.api.services.prompts import get_prompt, get_version
from promptsuite.api.services.runs import get_suite
from promptsuite.api.services.targets import targets_by_name
from promptsuite.engine.gates import GateConfig

router = APIRouter(prefix="/suites", tags=["suites"])


def _run_brief(run: Run | None) -> dict[str, Any] | None:
    if run is None:
        return None
    models = run.summary.get("models") or []
    total = sum(m["total"] for m in models)
    passed = sum(m["passed"] for m in models)
    gate = run.summary.get("gate")
    return {
        "id": run.id,
        "status": run.status,
        "label": run.label,
        "models": run.models,
        "promptVersion": run.prompt_version,
        "passRate": round(passed / total, 4) if total else None,
        "gatePassed": gate.get("passed") if isinstance(gate, dict) else None,
        "createdAt": run.created_at.isoformat(),
    }


def suite_out(db: DbSession, suite: Suite, *, with_cases: bool = False) -> dict[str, Any]:
    last = db.scalar(select(Run).where(Run.suite_id == suite.id).order_by(Run.created_at.desc()).limit(1))
    baseline = db.get(Run, suite.baseline_run_id) if suite.baseline_run_id else None
    run_count = db.scalar(select(func.count()).select_from(Run).where(Run.suite_id == suite.id)) or 0
    latest = suite.prompt.versions[-1].version if suite.prompt.versions else None
    out: dict[str, Any] = {
        "id": suite.id,
        "slug": suite.slug,
        "name": suite.name,
        "description": suite.description,
        "prompt": {"id": suite.prompt.id, "slug": suite.prompt.slug, "name": suite.prompt.name, "latestVersion": latest},
        "promptVersion": suite.prompt_version,
        "defaultModels": suite.default_models,
        "defaultAssertions": suite.default_assertions,
        "gate": GateConfig.model_validate(suite.gate or {}).model_dump(),
        "concurrency": suite.concurrency,
        "timeoutMs": suite.timeout_ms,
        "maxRetries": suite.max_retries,
        "baselineRunId": suite.baseline_run_id,
        "baseline": _run_brief(baseline),
        "lastRun": _run_brief(last),
        "caseCount": len(suite.cases),
        "runCount": run_count,
        "updatedAt": suite.updated_at.isoformat(),
    }
    if with_cases:
        out["cases"] = [CaseOut.model_validate(c).model_dump(by_alias=True, mode="json") for c in suite.cases]
    return out


def _check_models(db: DbSession, names: list[str]) -> None:
    found = targets_by_name(db, names)
    missing = [n for n in names if n not in found]
    if missing:
        raise validation(f"Unknown model target(s): {', '.join(missing)}", "defaultModels")


@router.get("")
def list_suites(_: Viewer, db: DbSession) -> dict[str, Any]:
    suites = db.scalars(select(Suite).order_by(Suite.name)).all()
    return {"data": [suite_out(db, s) for s in suites]}


@router.post("", status_code=201)
def create_suite(body: SuiteIn, user: Editor, db: DbSession) -> dict[str, Any]:
    if db.scalar(select(Suite).where(Suite.slug == body.slug)):
        raise conflict(f"A suite with slug '{body.slug}' already exists")
    prompt = get_prompt(db, body.prompt_id)
    if body.prompt_version is not None:
        get_version(prompt, body.prompt_version)
    _check_models(db, body.default_models)
    suite = Suite(
        slug=body.slug,
        name=body.name,
        description=body.description,
        prompt_id=prompt.id,
        prompt_version=body.prompt_version,
        default_models=body.default_models,
        default_assertions=body.default_assertions,
        gate=body.gate,
        concurrency=body.concurrency,
        timeout_ms=body.timeout_ms,
        max_retries=body.max_retries,
        created_by=user.id,
    )
    for i, c in enumerate(body.cases):
        suite.cases.append(
            TestCase(key=c.key, name=c.name, variables=c.variables, assertions=c.assertions, tags=c.tags, enabled=c.enabled, position=i)
        )
    db.add(suite)
    db.commit()
    return {"suite": suite_out(db, suite, with_cases=True)}


@router.get("/{ref}")
def get_one(ref: str, _: Viewer, db: DbSession) -> dict[str, Any]:
    return {"suite": suite_out(db, get_suite(db, ref), with_cases=True)}


@router.patch("/{ref}")
def update_suite(ref: str, body: SuitePatch, _: Editor, db: DbSession) -> dict[str, Any]:
    suite = get_suite(db, ref)
    data = body.model_dump(exclude_unset=True)
    if "prompt_version" in data:
        if data["prompt_version"] is not None:
            get_version(suite.prompt, data["prompt_version"])
        suite.prompt_version = data.pop("prompt_version")
    if data.get("default_models") is not None:
        _check_models(db, data["default_models"])
    for field, value in data.items():
        if value is not None:
            setattr(suite, field, value)
    db.commit()
    return {"suite": suite_out(db, suite, with_cases=True)}


@router.delete("/{ref}", status_code=204)
def delete_suite(ref: str, _: Admin, db: DbSession) -> None:
    suite = get_suite(db, ref)
    suite.baseline_run_id = None
    db.flush()
    db.delete(suite)
    db.commit()


@router.put("/{ref}/baseline")
def set_baseline(ref: str, body: BaselineIn, _: Editor, db: DbSession) -> dict[str, Any]:
    suite = get_suite(db, ref)
    if body.run_id is not None:
        run = db.get(Run, body.run_id)
        if run is None or run.suite_id != suite.id:
            raise not_found("Run")
        if run.status != RunStatus.COMPLETED.value:
            raise bad_request("Only completed runs can be pinned as the baseline")
    suite.baseline_run_id = body.run_id
    db.commit()
    return {"suite": suite_out(db, suite)}


@router.post("/{ref}/cases", status_code=201)
def add_case(ref: str, body: CaseIn, _: Editor, db: DbSession) -> dict[str, Any]:
    suite = get_suite(db, ref)
    if any(c.key == body.key for c in suite.cases):
        raise conflict(f"A case with key '{body.key}' already exists in this suite")
    case = TestCase(**body.model_dump(), position=max((c.position for c in suite.cases), default=-1) + 1)
    suite.cases.append(case)
    db.commit()
    return {"case": CaseOut.model_validate(case).model_dump(by_alias=True, mode="json")}


def _case(db: DbSession, suite: Suite, case_id: str) -> TestCase:
    case = db.get(TestCase, case_id)
    if case is None or case.suite_id != suite.id:
        raise not_found("Test case")
    return case


@router.patch("/{ref}/cases/{case_id}")
def update_case(ref: str, case_id: str, body: CasePatch, _: Editor, db: DbSession) -> dict[str, Any]:
    case = _case(db, get_suite(db, ref), case_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(case, field, value)
    db.commit()
    return {"case": CaseOut.model_validate(case).model_dump(by_alias=True, mode="json")}


@router.delete("/{ref}/cases/{case_id}", status_code=204)
def delete_case(ref: str, case_id: str, _: Editor, db: DbSession) -> None:
    db.delete(_case(db, get_suite(db, ref), case_id))
    db.commit()


@router.get("/{ref}/trend")
def trend(ref: str, _: Viewer, db: DbSession, limit: int = Query(default=30, ge=1, le=200)) -> dict[str, Any]:
    """Per-run, per-model pass rate, score, latency and cost for the suite's most recent completed runs (oldest first)."""
    suite = get_suite(db, ref)
    runs = db.scalars(
        select(Run).where(Run.suite_id == suite.id, Run.status == RunStatus.COMPLETED.value).order_by(Run.created_at.desc()).limit(limit)
    ).all()
    points = []
    for run in reversed(runs):
        gate = run.summary.get("gate")
        points.append(
            {
                "runId": run.id,
                "label": run.label,
                "createdAt": run.created_at.isoformat(),
                "promptVersion": run.prompt_version,
                "isBaseline": run.id == suite.baseline_run_id,
                "gatePassed": gate.get("passed") if isinstance(gate, dict) else None,
                "models": camelize(run.summary.get("models") or []),
            }
        )
    return {"data": points}
