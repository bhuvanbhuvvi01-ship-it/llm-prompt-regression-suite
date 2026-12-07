import asyncio
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select

from promptsuite.api.config import get_settings
from promptsuite.api.deps import Admin, DbSession, Editor, Viewer
from promptsuite.api.errors import conflict, not_found, validation
from promptsuite.api.models import ModelTarget
from promptsuite.api.ratelimit import rate_limit
from promptsuite.api.schemas import ModelTargetIn, ModelTargetOut, ModelTargetPatch, PlaygroundIn, validate_target_config
from promptsuite.api.services.prompts import get_prompt, get_version
from promptsuite.api.services.targets import is_available, provider_env, targets_by_name, to_spec
from promptsuite.engine.executor import CaseSpec, Executor, PromptSpec, RunPolicy
from promptsuite.engine.pricing import default_pricing
from promptsuite.engine.providers import build_provider, provider_status
from promptsuite.engine.templating import TemplateError, render_messages

router = APIRouter(tags=["models"])
run_limit = Depends(rate_limit("runs", lambda: get_settings().run_rate_limit_per_minute))


def _out(target: ModelTarget) -> ModelTargetOut:
    out = ModelTargetOut.model_validate(target)
    out.available = is_available(target)
    return out


@router.get("/providers")
def providers(_: Viewer) -> dict[str, Any]:
    return {"data": provider_status(provider_env())}


@router.get("/models")
def list_models(_: Viewer, db: DbSession) -> dict[str, list[ModelTargetOut]]:
    rows = db.scalars(select(ModelTarget).order_by(ModelTarget.provider, ModelTarget.name)).all()
    return {"data": [_out(t) for t in rows]}


@router.post("/models", status_code=201)
def create_model(body: ModelTargetIn, _: Admin, db: DbSession) -> dict[str, ModelTargetOut]:
    if db.scalar(select(ModelTarget).where(ModelTarget.name == body.name)):
        raise conflict(f"A model target named '{body.name}' already exists")
    pricing = default_pricing(body.provider_model)
    target = ModelTarget(
        name=body.name,
        provider=body.provider,
        provider_model=body.provider_model,
        description=body.description,
        config=body.config,
        input_price_per_mtok=body.input_price_per_mtok if body.input_price_per_mtok is not None else pricing.input_per_mtok,
        output_price_per_mtok=body.output_price_per_mtok if body.output_price_per_mtok is not None else pricing.output_per_mtok,
        enabled=body.enabled,
    )
    db.add(target)
    db.commit()
    return {"model": _out(target)}


def _get(db: DbSession, model_id: str) -> ModelTarget:
    target = db.get(ModelTarget, model_id)
    if target is None:
        raise not_found("Model target")
    return target


@router.patch("/models/{model_id}")
def update_model(model_id: str, body: ModelTargetPatch, _: Admin, db: DbSession) -> dict[str, ModelTargetOut]:
    target = _get(db, model_id)
    if body.config is not None:
        try:
            validate_target_config(target.provider, body.config)
        except ValueError as exc:
            raise validation(str(exc), "config") from exc
        target.config = body.config
    for field in ("description", "provider_model", "enabled"):
        value = getattr(body, field)
        if value is not None:
            setattr(target, field, value)
    for field in ("input_price_per_mtok", "output_price_per_mtok"):
        value = getattr(body, field)
        if value is not None:
            setattr(target, field, Decimal(value))
    db.commit()
    return {"model": _out(target)}


@router.delete("/models/{model_id}", status_code=204)
def delete_model(model_id: str, _: Admin, db: DbSession) -> None:
    # Past runs keep a frozen copy of the target in their plan, so history is unaffected.
    db.delete(_get(db, model_id))
    db.commit()


@router.post("/playground", dependencies=[run_limit])
async def playground(body: PlaygroundIn, _: Editor, db: DbSession) -> dict[str, Any]:
    """Renders a prompt version with variables and calls each selected model once (no assertions, nothing stored)."""
    prompt = get_prompt(db, body.prompt_id)
    version = get_version(prompt, body.version)
    try:
        messages = render_messages(version.system_template, version.user_template, body.variables)
    except TemplateError as exc:
        raise validation(str(exc), "variables") from exc
    found = targets_by_name(db, body.models)
    specs = []
    for name in body.models:
        target = found.get(name)
        if target is None or not target.enabled or not is_available(target):
            raise validation(f"Model target '{name}' is unknown, disabled or not configured", "models")
        specs.append(to_spec(target))
    env = provider_env()
    executor = Executor(
        PromptSpec(
            system_template=version.system_template,
            user_template=version.user_template,
            temperature=version.temperature,
            max_tokens=version.max_tokens,
        ),
        specs,
        RunPolicy(concurrency=len(specs), timeout_ms=60_000, max_retries=1),
        lambda spec: build_provider(spec, env),
    )
    results = await asyncio.wait_for(executor.run([CaseSpec(key="playground", name="Playground", variables=body.variables)]), timeout=120)
    return {
        "messages": [m.model_dump() for m in messages],
        "results": [
            {
                "model": r.model,
                "status": r.status,
                "output": r.output,
                "error": r.error,
                "latencyMs": r.latency_ms,
                "promptTokens": r.prompt_tokens,
                "completionTokens": r.completion_tokens,
                "costUsd": r.cost_usd,
            }
            for r in results
        ],
    }
