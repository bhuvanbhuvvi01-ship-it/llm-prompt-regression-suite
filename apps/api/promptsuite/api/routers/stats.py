from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter
from sqlalchemy import func, select

from promptsuite.api.deps import DbSession, Viewer
from promptsuite.api.models import Prompt, Run, RunResult, RunStatus, Suite, TestCase
from promptsuite.api.routers.runs import run_out

router = APIRouter(prefix="/stats", tags=["stats"])


@router.get("/overview")
def overview(_: Viewer, db: DbSession) -> dict[str, Any]:
    since = datetime.now(UTC) - timedelta(days=7)

    def count(query: Any) -> int:
        return int(db.scalar(query) or 0)

    completed = db.scalars(select(Run).where(Run.status == RunStatus.COMPLETED.value).order_by(Run.created_at.desc()).limit(40)).all()
    gated = [r for r in completed if isinstance(r.summary.get("gate"), dict)]
    failing_gates = [r for r in gated if not r.summary["gate"].get("passed")]

    # Pass-rate trend: one point per completed run (oldest first) per suite.
    suites = {s.id: s for s in db.scalars(select(Suite)).all()}
    trend = []
    for run in reversed(completed):
        models = run.summary.get("models") or []
        total = sum(m["total"] for m in models)
        if not total:
            continue
        trend.append(
            {
                "runId": run.id,
                "suite": suites[run.suite_id].slug if run.suite_id in suites else run.suite_id,
                "createdAt": run.created_at.isoformat(),
                "passRate": round(sum(m["passed"] for m in models) / total, 4),
                "gatePassed": run.summary["gate"].get("passed") if isinstance(run.summary.get("gate"), dict) else None,
            }
        )

    # Latency / cost / pass rate per model across completed results of the last 30 days.
    window = datetime.now(UTC) - timedelta(days=30)
    per_model = db.execute(
        select(
            RunResult.model,
            func.count(),
            func.avg(RunResult.latency_ms),
            func.percentile_cont(0.95).within_group(RunResult.latency_ms),
            func.avg(RunResult.cost_usd),
            func.sum(RunResult.cost_usd),
            func.avg(RunResult.prompt_tokens + RunResult.completion_tokens),
            func.count().filter(RunResult.status == "passed"),
        )
        .join(Run, Run.id == RunResult.run_id)
        .where(Run.created_at >= window)
        .group_by(RunResult.model)
        .order_by(RunResult.model)
    ).all()
    models = [
        {
            "model": m,
            "calls": n,
            "avgLatencyMs": round(float(avg_lat), 1) if avg_lat is not None else None,
            "p95LatencyMs": round(float(p95), 1) if p95 is not None else None,
            "avgCostUsd": float(avg_cost or 0),
            "totalCostUsd": float(total_cost or 0),
            "avgTokens": round(float(avg_tokens or 0), 1),
            "passRate": round(int(passed or 0) / n, 4) if n else None,
        }
        for m, n, avg_lat, p95, avg_cost, total_cost, avg_tokens, passed in per_model
    ]
    recent = db.scalars(select(Run).order_by(Run.created_at.desc()).limit(8)).all()
    return {
        "totals": {
            "prompts": count(select(func.count()).select_from(Prompt)),
            "suites": count(select(func.count()).select_from(Suite)),
            "cases": count(select(func.count()).select_from(TestCase)),
            "runs": count(select(func.count()).select_from(Run)),
            "runs7d": count(select(func.count()).select_from(Run).where(Run.created_at >= since)),
            "activeRuns": count(
                select(func.count()).select_from(Run).where(Run.status.in_([RunStatus.QUEUED.value, RunStatus.RUNNING.value]))
            ),
            "gateFailures": len(failing_gates),
            "gatedRuns": len(gated),
            "spend30dUsd": round(sum(m["totalCostUsd"] for m in models), 6),
        },
        "passRateTrend": trend,
        "models": models,
        "recentRuns": [run_out(db, r) for r in recent],
    }
