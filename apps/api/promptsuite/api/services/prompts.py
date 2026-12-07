from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from promptsuite.api.errors import not_found
from promptsuite.api.models import Prompt, PromptVersion


def get_prompt(db: Session, ref: str) -> Prompt:
    prompt = db.scalar(select(Prompt).where(or_(Prompt.id == ref, Prompt.slug == ref)))
    if prompt is None:
        raise not_found("Prompt")
    return prompt


def get_version(prompt: Prompt, version: int | None) -> PromptVersion:
    if not prompt.versions:
        raise not_found("Prompt version")
    if version is None:
        return prompt.versions[-1]
    for v in prompt.versions:
        if v.version == version:
            return v
    raise not_found(f"Version {version} of prompt '{prompt.slug}'")
