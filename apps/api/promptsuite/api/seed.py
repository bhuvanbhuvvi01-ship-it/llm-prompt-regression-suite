"""Seeds demo data: users, model targets, versioned prompts and suites from `examples/promptsuite.yaml`,
then executes real evaluation runs with the built-in local models (baseline + candidates that
regress) and backdates them so the dashboard shows a week of history.

    python -m promptsuite.api.seed            # skips when data already exists
    python -m promptsuite.api.seed --force    # wipes PromptSuite's tables and reseeds

Environment: DATABASE_URL, SEED_PASSWORD (required: password of the demo users),
SEED_API_TOKEN (optional: creates an admin API token with this exact value, e.g. for CI),
SEED_CONFIG (optional: path to the project file).
"""

import argparse
import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from promptsuite.api.db import get_sessionmaker
from promptsuite.api.models import ApiToken, ModelTarget, Prompt, PromptVersion, Role, Run, RunStatus, Suite, TestCase, User
from promptsuite.api.schemas import RunIn
from promptsuite.api.security import API_TOKEN_PREFIX, hash_api_token, hash_password
from promptsuite.api.services.runs import create_run
from promptsuite.api.worker import RunWorker
from promptsuite.engine.templating import extract_variables
from promptsuite.project import ProjectFile, load_project

TABLES = "run_results, runs, test_cases, suites, prompt_versions, prompts, model_targets, api_tokens, users"

USERS = [
    ("admin@promptsuite.dev", "Ada Admin", Role.ADMIN),
    ("editor@promptsuite.dev", "Eli Editor", Role.EDITOR),
    ("viewer@promptsuite.dev", "Vic Viewer", Role.VIEWER),
]

# (suite, models, prompt version, label, days ago, pin as baseline)
DEMO_RUNS: list[tuple[str, list[str], int | None, str, float, bool]] = [
    ("ticket-triage", ["local/classifier-v1"], 2, "Baseline · classifier-v1 + prompt v2", 6.2, True),
    ("reply-quality", ["local/echo-v1"], None, "Baseline · echo-v1", 5.8, True),
    ("ticket-triage", ["local/classifier-v1"], 2, "Nightly", 5.1, False),
    ("order-extraction", ["local/extractor-v1"], 1, "Baseline · extractor-v1", 4.6, True),
    ("ticket-triage", ["local/classifier-v1"], 2, "Nightly", 4.0, False),
    ("ticket-triage", ["local/classifier-v1", "local/classifier-v2"], 2, "Bake-off · classifier-v1 vs v2", 3.1, False),
    ("order-extraction", ["local/extractor-v1", "local/extractor-v2"], 1, "Cost reduction · extractor-v2", 2.7, False),
    ("ticket-triage", ["local/classifier-v1"], 3, "PR #142 · prompt v3 simplifies labels", 2.2, False),
    ("reply-quality", ["local/echo-v1", "local/echo-terse"], None, "Experiment · max_words=12", 1.6, False),
    ("order-extraction", ["local/extractor-v1"], 2, "PR #147 · prompt v2 adds order date", 1.2, False),
    ("ticket-triage", ["local/classifier-v2"], 2, "Candidate · upgrade to classifier-v2", 0.6, False),
    ("ticket-triage", ["local/classifier-v1"], 2, "Nightly", 0.1, False),
]


def find_config() -> Path:
    env = os.environ.get("SEED_CONFIG")
    candidates = [Path(env)] if env else []
    here = Path(__file__).resolve()
    candidates += [Path.cwd() / "examples" / "promptsuite.yaml", *(p / "examples" / "promptsuite.yaml" for p in here.parents)]
    for c in candidates:
        if c.is_file():
            return c
    raise SystemExit("seed: cannot find examples/promptsuite.yaml (set SEED_CONFIG)")


def import_project(db: Session, project: ProjectFile, owner: User) -> None:
    """Creates model targets, prompts (with full version history) and suites from a project file."""
    for m in project.models:
        spec = m.spec()
        db.add(
            ModelTarget(
                name=m.name,
                provider=m.provider,
                provider_model=m.provider_model,
                description=m.description,
                config=m.config,
                input_price_per_mtok=spec.pricing.input_per_mtok,
                output_price_per_mtok=spec.pricing.output_per_mtok,
            )
        )
    prompts: dict[str, Prompt] = {}
    base = datetime.now(UTC) - timedelta(days=14)
    for p in project.prompts:
        prompt = Prompt(slug=p.slug, name=p.name, description=p.description, created_by=owner.id, created_at=base, updated_at=base)
        for i, v in enumerate(p.versions, start=1):
            prompt.versions.append(
                PromptVersion(
                    version=i,
                    system_template=v.system_template,
                    user_template=v.user_template,
                    variables=extract_variables(v.system_template or "", v.user_template),
                    temperature=v.temperature,
                    max_tokens=v.max_tokens,
                    message=v.message or ("Initial version" if i == 1 else f"Version {i}"),
                    created_by=owner.id,
                    created_at=base + timedelta(days=3 * (i - 1)),
                )
            )
        db.add(prompt)
        prompts[p.slug] = prompt
    db.flush()
    for s in project.suites:
        suite = Suite(
            slug=s.slug,
            name=s.name,
            description=s.description,
            prompt_id=prompts[s.prompt].id,
            prompt_version=s.prompt_version,
            default_models=s.models,
            default_assertions=s.default_assertions,
            gate=s.gate.model_dump(),
            concurrency=s.concurrency,
            timeout_ms=s.timeout_ms,
            max_retries=s.max_retries,
            created_by=owner.id,
        )
        for i, c in enumerate(s.cases):
            suite.cases.append(
                TestCase(key=c.key, name=c.name, variables=c.variables, assertions=c.assertions, tags=c.tags, enabled=c.enabled, position=i)
            )
        db.add(suite)
    db.commit()


def _backdate(db: Session, run: Run, days_ago: float) -> None:
    start = datetime.now(UTC) - timedelta(days=days_ago)
    duration = (run.finished_at - run.started_at) if run.finished_at and run.started_at else timedelta(seconds=2)
    run.created_at = start - timedelta(seconds=3)
    run.started_at = start
    run.finished_at = start + duration
    run.heartbeat_at = run.finished_at
    db.commit()


def seed(force: bool = False, runs: bool = True) -> bool:
    password = os.environ.get("SEED_PASSWORD")
    if not password or len(password) < 8:
        raise SystemExit("seed: set SEED_PASSWORD (at least 8 characters) for the demo users")
    sessions = get_sessionmaker()
    with sessions() as db:
        if (db.scalar(select(func.count()).select_from(User)) or 0) > 0:
            if not force:
                print("seed: data already exists, skipping (use --force to wipe and reseed)")
                return False
            db.execute(text(f"TRUNCATE {TABLES} CASCADE"))
            db.commit()
        users = [User(email=e, name=n, role=r, password_hash=hash_password(password)) for e, n, r in USERS]
        db.add_all(users)
        db.commit()
        admin = users[0]
        token = os.environ.get("SEED_API_TOKEN")
        if token:
            if not token.startswith(API_TOKEN_PREFIX) or len(token) < 24:
                raise SystemExit(f"seed: SEED_API_TOKEN must start with '{API_TOKEN_PREFIX}' and be at least 24 characters")
            db.add(ApiToken(user_id=admin.id, name="Seeded CI token", token_hash=hash_api_token(token), display_prefix=token[:10]))
            db.commit()
        config = find_config()
        import_project(db, load_project(config), admin)
        print(f"seed: imported {config}")
        if not runs:
            return True
        worker = RunWorker(sessions)
        for slug, models, version, label, days_ago, pin in DEMO_RUNS:
            suite = db.scalar(select(Suite).where(Suite.slug == slug))
            if suite is None:
                continue
            run = create_run(db, suite, RunIn(models=models, prompt_version=version, label=label, source="ui"), users[1])
            asyncio.run(worker.drain())
            db.refresh(run)
            if pin and run.status == RunStatus.COMPLETED.value:
                suite.baseline_run_id = run.id
                db.commit()
            _backdate(db, run, days_ago)
            print(f"seed: {slug:<18} {run.status:<9} {label}")
        spent = sum(float(m.get("cost_usd", 0)) for r in db.scalars(select(Run)).all() for m in r.summary.get("models") or [])
        print(f"seed: done ({len(DEMO_RUNS)} runs, ~${Decimal(str(spent)):.4f} simulated spend)")
    return True


def main() -> None:  # pragma: no cover - process entry point
    parser = argparse.ArgumentParser(description="Seed PromptSuite demo data")
    parser.add_argument("--force", action="store_true", help="wipe PromptSuite's tables first")
    parser.add_argument("--no-runs", action="store_true", help="import prompts and suites only")
    args = parser.parse_args()
    seed(force=args.force, runs=not args.no_runs)
    sys.exit(0)


if __name__ == "__main__":  # pragma: no cover
    main()
