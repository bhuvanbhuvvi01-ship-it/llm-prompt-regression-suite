from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import Session

from promptsuite.api.models import ModelTarget
from promptsuite.engine.pricing import Pricing
from promptsuite.engine.providers import ProviderEnv, TargetSpec


@lru_cache
def provider_env() -> ProviderEnv:
    return ProviderEnv.from_env()


def to_spec(target: ModelTarget) -> TargetSpec:
    return TargetSpec(
        name=target.name,
        provider=target.provider,
        provider_model=target.provider_model,
        config=dict(target.config or {}),
        pricing=Pricing(input_per_mtok=target.input_price_per_mtok, output_per_mtok=target.output_price_per_mtok),
    )


def is_available(target: ModelTarget, env: ProviderEnv | None = None) -> bool:
    """Whether a target can be called with the current environment (local models always can)."""
    env = env or provider_env()
    config = target.config or {}
    if target.provider == "local":
        return True
    if config.get("api_key_env"):
        return env.secret(str(config["api_key_env"])) is not None
    if target.provider == "openai":
        # Self-hosted OpenAI-compatible servers (Ollama, vLLM) often need no key, only a base URL.
        return bool(env.openai_api_key or config.get("base_url") or env.openai_base_url != ProviderEnv.openai_base_url)
    return bool(env.anthropic_api_key)


def targets_by_name(db: Session, names: list[str]) -> dict[str, ModelTarget]:
    rows = db.scalars(select(ModelTarget).where(ModelTarget.name.in_(names))).all() if names else []
    return {t.name: t for t in rows}
