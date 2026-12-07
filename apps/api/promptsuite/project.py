"""`promptsuite.yaml`: a declarative project file with model targets, versioned prompts and suites.

The CLI runs suites straight from this file (local mode, no server needed) and the server's seed
imports the same file, so the demo data and the CI dogfooding use one source of truth.
"""

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from promptsuite.engine.assertions import parse_assertions
from promptsuite.engine.executor import CaseSpec, PromptSpec, RunPolicy
from promptsuite.engine.gates import GateConfig
from promptsuite.engine.pricing import Pricing, default_pricing
from promptsuite.engine.providers.base import TargetSpec
from promptsuite.engine.providers.local import parse_local_config


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ModelDef(_Strict):
    name: str = Field(min_length=1, max_length=100)
    provider: Literal["local", "openai", "anthropic"]
    provider_model: str
    description: str = ""
    config: dict[str, Any] = Field(default_factory=dict)
    pricing: Pricing | None = None

    @model_validator(mode="after")
    def _local(self) -> "ModelDef":
        if self.provider == "local":
            parse_local_config(self.config)
        return self

    def spec(self) -> TargetSpec:
        return TargetSpec(
            name=self.name,
            provider=self.provider,
            provider_model=self.provider_model,
            config=self.config,
            pricing=self.pricing or default_pricing(self.provider_model),
        )


class PromptVersionDef(_Strict):
    message: str = ""
    system_template: str | None = None
    user_template: str
    temperature: float | None = None
    max_tokens: int | None = None


class PromptDef(_Strict):
    slug: str
    name: str
    description: str = ""
    versions: list[PromptVersionDef] = Field(min_length=1)


class CaseDef(_Strict):
    key: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    name: str
    variables: dict[str, Any] = Field(default_factory=dict)
    assertions: list[dict[str, Any]] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    enabled: bool = True

    @field_validator("assertions")
    @classmethod
    def _assertions(cls, v: list[dict[str, Any]]) -> list[dict[str, Any]]:
        parse_assertions(v)
        return v


class SuiteDef(_Strict):
    slug: str
    name: str
    description: str = ""
    prompt: str
    prompt_version: int | None = Field(default=None, ge=1)
    models: list[str] = Field(min_length=1)
    concurrency: int = Field(default=4, ge=1, le=32)
    timeout_ms: int = Field(default=30_000, ge=10)
    max_retries: int = Field(default=2, ge=0, le=6)
    default_assertions: list[dict[str, Any]] = Field(default_factory=list)
    gate: GateConfig = Field(default_factory=GateConfig)
    cases: list[CaseDef] = Field(min_length=1)

    @field_validator("default_assertions")
    @classmethod
    def _assertions(cls, v: list[dict[str, Any]]) -> list[dict[str, Any]]:
        parse_assertions(v)
        return v


class ProjectFile(_Strict):
    version: Literal[1] = 1
    models: list[ModelDef] = Field(default_factory=list)
    prompts: list[PromptDef] = Field(default_factory=list)
    suites: list[SuiteDef] = Field(default_factory=list)

    @model_validator(mode="after")
    def _references(self) -> "ProjectFile":
        models = {m.name for m in self.models}
        prompts = {p.slug: p for p in self.prompts}
        for kind, names in (("model", [m.name for m in self.models]), ("prompt", list(prompts)), ("suite", [s.slug for s in self.suites])):
            dupes = sorted({n for n in names if names.count(n) > 1})
            if dupes:
                raise ValueError(f"duplicate {kind} name(s): {', '.join(dupes)}")
        for suite in self.suites:
            if suite.prompt not in prompts:
                raise ValueError(f"suite '{suite.slug}' references unknown prompt '{suite.prompt}'")
            if suite.prompt_version is not None and suite.prompt_version > len(prompts[suite.prompt].versions):
                raise ValueError(f"suite '{suite.slug}' pins prompt version {suite.prompt_version}, which does not exist")
            for name in suite.models:
                if name not in models:
                    raise ValueError(f"suite '{suite.slug}' references unknown model '{name}'")
            keys = [c.key for c in suite.cases]
            dupes = sorted({k for k in keys if keys.count(k) > 1})
            if dupes:
                raise ValueError(f"suite '{suite.slug}' has duplicate case keys: {', '.join(dupes)}")
            for a in suite.default_assertions + [a for c in suite.cases for a in c.assertions]:
                if a.get("type") == "llm_judge" and a.get("model") not in models:
                    raise ValueError(f"suite '{suite.slug}' uses unknown judge model '{a.get('model')}'")
        return self

    def model(self, name: str) -> ModelDef:
        for m in self.models:
            if m.name == name:
                return m
        raise KeyError(f"unknown model '{name}'")

    def prompt(self, slug: str) -> PromptDef:
        for p in self.prompts:
            if p.slug == slug:
                return p
        raise KeyError(f"unknown prompt '{slug}'")

    def suite(self, slug: str) -> SuiteDef:
        for s in self.suites:
            if s.slug == slug:
                return s
        raise KeyError(f"unknown suite '{slug}' (available: {', '.join(s.slug for s in self.suites)})")


class ResolvedSuite(BaseModel):
    suite: SuiteDef
    prompt_version: int
    prompt: PromptSpec
    targets: list[TargetSpec]
    judges: dict[str, TargetSpec]
    cases: list[CaseSpec]
    policy: RunPolicy


def resolve(project: ProjectFile, slug: str, models: list[str] | None = None, prompt_version: int | None = None) -> ResolvedSuite:
    suite = project.suite(slug)
    prompt = project.prompt(suite.prompt)
    number = prompt_version or suite.prompt_version or len(prompt.versions)
    if not 1 <= number <= len(prompt.versions):
        raise KeyError(f"prompt '{prompt.slug}' has no version {number} (latest is {len(prompt.versions)})")
    version = prompt.versions[number - 1]
    names = list(dict.fromkeys(models or suite.models))
    judge_names = {
        str(a["model"]) for a in suite.default_assertions + [a for c in suite.cases for a in c.assertions] if a.get("type") == "llm_judge"
    }
    return ResolvedSuite(
        suite=suite,
        prompt_version=number,
        prompt=PromptSpec(
            system_template=version.system_template,
            user_template=version.user_template,
            temperature=version.temperature,
            max_tokens=version.max_tokens,
        ),
        targets=[project.model(n).spec() for n in names],
        judges={n: project.model(n).spec() for n in sorted(judge_names)},
        cases=[CaseSpec(key=c.key, name=c.name, variables=c.variables, assertions=c.assertions) for c in suite.cases if c.enabled],
        policy=RunPolicy(concurrency=suite.concurrency, timeout_ms=suite.timeout_ms, max_retries=suite.max_retries),
    )


def load_project(path: str | Path) -> ProjectFile:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a mapping at the top level")
    return ProjectFile.model_validate(data)
