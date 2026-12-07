"""Provider interface shared by the built-in local models and the HTTP adapters."""

import os
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from promptsuite.engine.pricing import Pricing
from promptsuite.engine.templating import Message

ProviderKind = Literal["local", "openai", "anthropic"]


class TargetSpec(BaseModel):
    """A model target: which provider and model to call, how, and what it costs."""

    name: str = Field(min_length=1, max_length=100)
    provider: ProviderKind
    provider_model: str = Field(min_length=1, max_length=200)
    config: dict[str, Any] = Field(default_factory=dict)
    pricing: Pricing = Field(default_factory=Pricing)


class CompletionRequest(BaseModel):
    model: str
    messages: list[Message]
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=200_000)
    attempt: int = Field(default=1, ge=1)


class CompletionResult(BaseModel):
    text: str
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    finish_reason: str | None = None
    # True when the provider reported no usage and the counts come from the local estimator.
    usage_estimated: bool = False


class ProviderError(Exception):
    """A failed model call. `retryable` marks transient failures (rate limits, timeouts, 5xx)."""

    def __init__(
        self, message: str, *, retryable: bool, status_code: int | None = None, retry_after_s: float | None = None, kind: str = "error"
    ) -> None:
        super().__init__(message)
        self.message = message
        self.retryable = retryable
        self.status_code = status_code
        self.retry_after_s = retry_after_s
        self.kind = kind
        self.attempts = 1


class Provider(Protocol):
    async def complete(self, request: CompletionRequest) -> CompletionResult: ...

    async def aclose(self) -> None: ...


@dataclass(frozen=True)
class ProviderEnv:
    """Provider credentials and endpoints. Keys only ever come from the environment."""

    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key: str | None = None
    anthropic_base_url: str = "https://api.anthropic.com"
    anthropic_api_key: str | None = None
    anthropic_version: str = "2023-06-01"
    http_timeout_s: float = 120.0
    extra: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> "ProviderEnv":
        env = dict(os.environ if environ is None else environ)
        return cls(
            openai_base_url=env.get("OPENAI_BASE_URL") or cls.openai_base_url,
            openai_api_key=env.get("OPENAI_API_KEY") or None,
            anthropic_base_url=env.get("ANTHROPIC_BASE_URL") or cls.anthropic_base_url,
            anthropic_api_key=env.get("ANTHROPIC_API_KEY") or None,
            anthropic_version=env.get("ANTHROPIC_VERSION") or cls.anthropic_version,
            http_timeout_s=float(env.get("PROVIDER_HTTP_TIMEOUT_S") or cls.http_timeout_s),
            extra=env,
        )

    def secret(self, env_name: str | None) -> str | None:
        """Resolves a target's `api_key_env` (the *name* of an env var, never the key itself)."""
        if not env_name:
            return None
        return self.extra.get(env_name) or None


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    return max(0.0, min(seconds, 120.0))
