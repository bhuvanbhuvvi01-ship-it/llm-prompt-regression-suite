"""Request/response schemas. Resource fields are camelCase on the wire; configuration documents
(assertions, gate thresholds, local-model config) keep the snake_case keys used by the CLI's YAML."""

import re
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

from promptsuite.api.models import Role
from promptsuite.engine.assertions import parse_assertions
from promptsuite.engine.gates import GateConfig
from promptsuite.engine.providers.local import parse_local_config
from promptsuite.engine.templating import extract_variables

SLUG = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
MODEL_NAME = r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$"


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True, extra="forbid")


class Out(BaseModel):
    """Response models: camelCase on serialisation."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True, serialize_by_alias=True)


def _check_assertions(value: list[dict[str, Any]]) -> list[dict[str, Any]]:
    try:
        parse_assertions(value)
    except ValueError as exc:
        raise ValueError(_first_error(exc)) from exc
    return value


def _first_error(exc: ValueError) -> str:
    errors = getattr(exc, "errors", None)
    if callable(errors):
        items = errors()
        if items:
            e = items[0]
            loc = ".".join(str(p) for p in e.get("loc", ()))
            return f"{loc}: {e.get('msg', 'invalid')}".removeprefix(": ").replace("Value error, ", "")
    return str(exc)


# ---------------------------------------------------------------- auth & users


class RegisterIn(CamelModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.lower()

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v


class LoginIn(CamelModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserOut(Out):
    id: str
    email: str
    name: str
    role: Role
    created_at: datetime


class SessionOut(Out):
    user: UserOut


class RoleIn(CamelModel):
    role: Role


class TokenIn(CamelModel):
    name: str = Field(min_length=1, max_length=100)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class TokenOut(Out):
    id: str
    name: str
    display_prefix: str
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None


class TokenCreatedOut(Out):
    token: str
    api_token: TokenOut


# ---------------------------------------------------------------- model targets


class ModelTargetIn(CamelModel):
    name: str = Field(min_length=1, max_length=100, pattern=MODEL_NAME)
    provider: Literal["local", "openai", "anthropic"]
    provider_model: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=500)
    config: dict[str, Any] = Field(default_factory=dict)
    input_price_per_mtok: Decimal | None = Field(default=None, ge=0, le=100_000)
    output_price_per_mtok: Decimal | None = Field(default=None, ge=0, le=100_000)
    enabled: bool = True

    @model_validator(mode="after")
    def _config(self) -> "ModelTargetIn":
        validate_target_config(self.provider, self.config)
        return self


def validate_target_config(provider: str, config: dict[str, Any]) -> None:
    if provider == "local":
        try:
            parse_local_config(config)
        except ValueError as exc:
            raise ValueError(f"config: {_first_error(exc)}") from exc
        return
    for key in ("api_key", "apiKey", "key", "token"):
        if key in config:
            raise ValueError("config: API keys are never stored; set api_key_env to the name of an environment variable")
    allowed = {"base_url", "api_key_env", "stream", "extra_body", "default_max_tokens"}
    unknown = set(config) - allowed
    if unknown:
        raise ValueError(f"config: unknown key(s) {sorted(unknown)}; allowed: {sorted(allowed)}")
    if "base_url" in config and not re.match(r"^https?://", str(config["base_url"])):
        raise ValueError("config.base_url must be an http(s) URL")
    if "api_key_env" in config and not re.match(r"^[A-Z_][A-Z0-9_]*$", str(config["api_key_env"])):
        raise ValueError("config.api_key_env must be an environment variable name like MY_PROVIDER_KEY")


class ModelTargetPatch(CamelModel):
    description: str | None = Field(default=None, max_length=500)
    provider_model: str | None = Field(default=None, min_length=1, max_length=200)
    config: dict[str, Any] | None = None
    input_price_per_mtok: Decimal | None = Field(default=None, ge=0, le=100_000)
    output_price_per_mtok: Decimal | None = Field(default=None, ge=0, le=100_000)
    enabled: bool | None = None


class ModelTargetOut(Out):
    id: str
    name: str
    provider: str
    provider_model: str
    description: str
    config: dict[str, Any]
    input_price_per_mtok: float
    output_price_per_mtok: float
    enabled: bool
    available: bool = True
    created_at: datetime


class PlaygroundIn(CamelModel):
    prompt_id: str
    version: int | None = Field(default=None, ge=1)
    variables: dict[str, Any] = Field(default_factory=dict)
    models: list[str] = Field(min_length=1, max_length=6)


# ---------------------------------------------------------------- prompts


class PromptVersionIn(CamelModel):
    system_template: str | None = Field(default=None, max_length=50_000)
    user_template: str = Field(min_length=1, max_length=50_000)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=200_000)
    message: str = Field(default="", max_length=500)


class PromptIn(CamelModel):
    slug: str = Field(min_length=2, max_length=80, pattern=SLUG)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=5000)
    version: PromptVersionIn


class PromptPatch(CamelModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=5000)


class PromptVersionOut(Out):
    id: str
    version: int
    system_template: str | None
    user_template: str
    variables: list[str]
    temperature: float | None
    max_tokens: int | None
    message: str
    author_name: str | None = None
    created_at: datetime


class PromptSummaryOut(Out):
    id: str
    slug: str
    name: str
    description: str
    latest_version: int
    version_count: int
    suite_count: int
    updated_at: datetime


class PromptOut(PromptSummaryOut):
    versions: list[PromptVersionOut]


class RenderIn(CamelModel):
    version: int | None = Field(default=None, ge=1)
    variables: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------- suites & cases


class CaseIn(CamelModel):
    key: str = Field(min_length=1, max_length=80, pattern=SLUG)
    name: str = Field(min_length=1, max_length=200)
    variables: dict[str, Any] = Field(default_factory=dict)
    assertions: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    tags: list[str] = Field(default_factory=list, max_length=20)
    enabled: bool = True

    _v = field_validator("assertions")(_check_assertions)


class CasePatch(CamelModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    variables: dict[str, Any] | None = None
    assertions: list[dict[str, Any]] | None = Field(default=None, max_length=50)
    tags: list[str] | None = Field(default=None, max_length=20)
    enabled: bool | None = None

    @field_validator("assertions")
    @classmethod
    def _assertions(cls, v: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
        return None if v is None else _check_assertions(v)


class CaseOut(Out):
    id: str
    key: str
    name: str
    variables: dict[str, Any]
    assertions: list[dict[str, Any]]
    tags: list[str]
    enabled: bool
    position: int
    updated_at: datetime


def _check_gate(v: dict[str, Any]) -> dict[str, Any]:
    try:
        return GateConfig.model_validate(v).model_dump()
    except ValueError as exc:
        raise ValueError(_first_error(exc)) from exc


class SuiteIn(CamelModel):
    slug: str = Field(min_length=2, max_length=80, pattern=SLUG)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=5000)
    prompt_id: str
    prompt_version: int | None = Field(default=None, ge=1)
    default_models: list[str] = Field(default_factory=list, max_length=10)
    default_assertions: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    gate: dict[str, Any] = Field(default_factory=dict)
    concurrency: int = Field(default=4, ge=1, le=32)
    timeout_ms: int = Field(default=30_000, ge=100, le=600_000)
    max_retries: int = Field(default=2, ge=0, le=6)
    cases: list[CaseIn] = Field(default_factory=list, max_length=2000)

    _a = field_validator("default_assertions")(_check_assertions)
    _g = field_validator("gate")(_check_gate)

    @model_validator(mode="after")
    def _unique_keys(self) -> "SuiteIn":
        keys = [c.key for c in self.cases]
        dupes = sorted({k for k in keys if keys.count(k) > 1})
        if dupes:
            raise ValueError(f"duplicate case keys: {', '.join(dupes)}")
        return self


class SuitePatch(CamelModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=5000)
    prompt_version: int | None = Field(default=None, ge=1)
    default_models: list[str] | None = Field(default=None, max_length=10)
    default_assertions: list[dict[str, Any]] | None = Field(default=None, max_length=20)
    gate: dict[str, Any] | None = None
    concurrency: int | None = Field(default=None, ge=1, le=32)
    timeout_ms: int | None = Field(default=None, ge=100, le=600_000)
    max_retries: int | None = Field(default=None, ge=0, le=6)

    @field_validator("default_assertions")
    @classmethod
    def _assertions(cls, v: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
        return None if v is None else _check_assertions(v)

    @field_validator("gate")
    @classmethod
    def _gate(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return None if v is None else _check_gate(v)


class BaselineIn(CamelModel):
    run_id: str | None


class RunIn(CamelModel):
    models: list[str] | None = Field(default=None, min_length=1, max_length=10)
    prompt_version: int | None = Field(default=None, ge=1)
    label: str = Field(default="", max_length=200)
    source: Literal["ui", "api", "cli", "ci"] = "api"
    git_ref: str | None = Field(default=None, max_length=200)
    git_sha: str | None = Field(default=None, max_length=64, pattern=r"^[0-9a-fA-F]{4,64}$")


def variables_used(system_template: str | None, user_template: str) -> list[str]:
    return extract_variables(system_template or "", user_template)
