"""Builds providers for model targets and reports which providers are usable."""

from typing import Any

import httpx

from promptsuite.engine.providers.anthropic import AnthropicProvider
from promptsuite.engine.providers.base import Provider, ProviderEnv, TargetSpec
from promptsuite.engine.providers.local import LocalProvider
from promptsuite.engine.providers.openai_compat import OpenAICompatibleProvider


def build_provider(target: TargetSpec, env: ProviderEnv, client: httpx.AsyncClient | None = None) -> Provider:
    if target.provider == "local":
        return LocalProvider(target.provider_model, target.config)
    if target.provider == "openai":
        return OpenAICompatibleProvider(target.provider_model, target.config, env, client)
    return AnthropicProvider(target.provider_model, target.config, env, client)


def provider_status(env: ProviderEnv) -> list[dict[str, Any]]:
    """What the UI shows on the Models page. Never includes secrets."""
    return [
        {"provider": "local", "configured": True, "baseUrl": None, "detail": "Built-in deterministic models; always available offline."},
        {
            "provider": "openai",
            "configured": bool(env.openai_api_key) or env.openai_base_url != ProviderEnv.openai_base_url,
            "baseUrl": env.openai_base_url,
            "detail": "OpenAI-compatible chat completions (OpenAI, Ollama, vLLM, LM Studio). Set OPENAI_BASE_URL / OPENAI_API_KEY.",
        },
        {
            "provider": "anthropic",
            "configured": bool(env.anthropic_api_key),
            "baseUrl": env.anthropic_base_url,
            "detail": "Anthropic Messages API. Set ANTHROPIC_API_KEY (and optionally ANTHROPIC_BASE_URL).",
        },
    ]
