from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from promptsuite.api.deps import Admin, DbSession, Editor, Viewer
from promptsuite.api.errors import conflict, validation
from promptsuite.api.models import Prompt, PromptVersion, Suite, User
from promptsuite.api.schemas import (
    PromptIn,
    PromptOut,
    PromptPatch,
    PromptSummaryOut,
    PromptVersionIn,
    PromptVersionOut,
    RenderIn,
    variables_used,
)
from promptsuite.api.services.common import camelize
from promptsuite.api.services.prompts import get_prompt, get_version
from promptsuite.engine.diffing import line_diff, word_diff
from promptsuite.engine.templating import TemplateError, render_messages

router = APIRouter(prefix="/prompts", tags=["prompts"])


def _version_out(v: PromptVersion) -> PromptVersionOut:
    out = PromptVersionOut.model_validate(v)
    out.author_name = v.author.name if v.author else None
    return out


def _summary(db: DbSession, p: Prompt) -> dict[str, Any]:
    suites = db.scalar(select(func.count()).select_from(Suite).where(Suite.prompt_id == p.id)) or 0
    return {
        "id": p.id,
        "slug": p.slug,
        "name": p.name,
        "description": p.description,
        "latest_version": p.versions[-1].version if p.versions else 0,
        "version_count": len(p.versions),
        "suite_count": suites,
        "updated_at": p.updated_at,
    }


def _new_version(prompt: Prompt, body: PromptVersionIn, user: User) -> PromptVersion:
    if not body.message and prompt.versions:
        raise validation("Describe what changed in this version", "message")
    latest = prompt.versions[-1] if prompt.versions else None
    if (
        latest
        and (latest.system_template or "") == (body.system_template or "")
        and latest.user_template == body.user_template
        and latest.temperature == body.temperature
        and latest.max_tokens == body.max_tokens
    ):
        raise conflict(f"Nothing changed since version {latest.version}")
    version = PromptVersion(
        version=(latest.version + 1) if latest else 1,
        system_template=body.system_template or None,
        user_template=body.user_template,
        variables=variables_used(body.system_template, body.user_template),
        temperature=body.temperature,
        max_tokens=body.max_tokens,
        message=body.message or "Initial version",
        created_by=user.id,
    )
    prompt.versions.append(version)
    return version


@router.get("")
def list_prompts(_: Viewer, db: DbSession) -> dict[str, list[PromptSummaryOut]]:
    prompts = db.scalars(select(Prompt).order_by(Prompt.updated_at.desc())).all()
    return {"data": [PromptSummaryOut.model_validate(_summary(db, p)) for p in prompts]}


@router.post("", status_code=201)
def create_prompt(body: PromptIn, user: Editor, db: DbSession) -> dict[str, PromptOut]:
    if db.scalar(select(Prompt).where(Prompt.slug == body.slug)):
        raise conflict(f"A prompt with slug '{body.slug}' already exists")
    prompt = Prompt(slug=body.slug, name=body.name, description=body.description, created_by=user.id)
    db.add(prompt)
    _new_version(prompt, body.version, user)
    db.commit()
    return {"prompt": _detail(db, prompt)}


def _detail(db: DbSession, prompt: Prompt) -> PromptOut:
    return PromptOut.model_validate({**_summary(db, prompt), "versions": [_version_out(v) for v in reversed(prompt.versions)]})


@router.get("/{ref}")
def get_one(ref: str, _: Viewer, db: DbSession) -> dict[str, PromptOut]:
    return {"prompt": _detail(db, get_prompt(db, ref))}


@router.patch("/{ref}")
def update_prompt(ref: str, body: PromptPatch, _: Editor, db: DbSession) -> dict[str, PromptOut]:
    prompt = get_prompt(db, ref)
    if body.name is not None:
        prompt.name = body.name
    if body.description is not None:
        prompt.description = body.description
    db.commit()
    return {"prompt": _detail(db, prompt)}


@router.delete("/{ref}", status_code=204)
def delete_prompt(ref: str, _: Admin, db: DbSession) -> None:
    prompt = get_prompt(db, ref)
    if db.scalar(select(func.count()).select_from(Suite).where(Suite.prompt_id == prompt.id)):
        raise conflict("This prompt is used by test suites; delete them first")
    db.delete(prompt)
    db.commit()


@router.post("/{ref}/versions", status_code=201)
def add_version(ref: str, body: PromptVersionIn, user: Editor, db: DbSession) -> dict[str, PromptVersionOut]:
    prompt = get_prompt(db, ref)
    version = _new_version(prompt, body, user)
    db.commit()
    return {"version": _version_out(version)}


@router.get("/{ref}/versions/{number}")
def get_version_route(ref: str, number: int, _: Viewer, db: DbSession) -> dict[str, PromptVersionOut]:
    return {"version": _version_out(get_version(get_prompt(db, ref), number))}


@router.get("/{ref}/diff")
def diff_versions(
    ref: str,
    _: Viewer,
    db: DbSession,
    from_version: int = Query(alias="from", ge=1),
    to_version: int = Query(alias="to", ge=1),
) -> dict[str, Any]:
    prompt = get_prompt(db, ref)
    a, b = get_version(prompt, from_version), get_version(prompt, to_version)
    return {
        "from": _version_out(a).model_dump(by_alias=True, mode="json"),
        "to": _version_out(b).model_dump(by_alias=True, mode="json"),
        "system": camelize(line_diff(a.system_template or "", b.system_template or "")),
        "user": camelize(line_diff(a.user_template, b.user_template)),
        "systemSimilarity": word_diff(a.system_template or "", b.system_template or "").similarity,
        "userSimilarity": word_diff(a.user_template, b.user_template).similarity,
        "addedVariables": [v for v in b.variables if v not in a.variables],
        "removedVariables": [v for v in a.variables if v not in b.variables],
        "params": {
            "temperature": {"from": a.temperature, "to": b.temperature},
            "maxTokens": {"from": a.max_tokens, "to": b.max_tokens},
        },
    }


@router.post("/{ref}/render")
def render(ref: str, body: RenderIn, _: Viewer, db: DbSession) -> dict[str, Any]:
    version = get_version(get_prompt(db, ref), body.version)
    try:
        messages = render_messages(version.system_template, version.user_template, body.variables)
    except TemplateError as exc:
        raise validation(str(exc), "variables") from exc
    return {"version": version.version, "messages": [m.model_dump() for m in messages]}
