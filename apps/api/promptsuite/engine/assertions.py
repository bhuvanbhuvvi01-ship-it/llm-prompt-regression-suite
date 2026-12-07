"""Assertion rules and their evaluation.

Deterministic rules (exact, contains, not_contains, regex, json_valid, json_schema, latency_ms,
token_count, cost_usd, length) are pure functions of the model output and its metrics. Two rules
consult a model: `semantic_similarity` (offline lexical similarity, or embeddings when configured)
and `llm_judge` (any model target acting as a judge, including the built-in rubric judge).

Text rules accept an optional `path` (e.g. `label` or `items.0.sku`): the output is parsed as JSON
and the rule applies to the value at that path.
"""

import json
import re
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Literal

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, Field, TypeAdapter, field_validator, model_validator

from promptsuite.engine.similarity import cosine, lexical_similarity
from promptsuite.engine.tokens import count_tokens


class _Base(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    weight: float = Field(default=1.0, gt=0, le=100)


class _TextBase(_Base):
    path: str | None = Field(default=None, max_length=200, description="JSON path (dot-separated) to test instead of the raw output")
    case_sensitive: bool = False


class ExactAssertion(_TextBase):
    type: Literal["exact"]
    value: str
    case_sensitive: bool = True
    trim: bool = True


class ContainsAssertion(_TextBase):
    type: Literal["contains"]
    value: str | list[str] = Field(description="Every listed string must appear")

    @field_validator("value")
    @classmethod
    def _non_empty(cls, v: str | list[str]) -> str | list[str]:
        if (isinstance(v, str) and not v) or (isinstance(v, list) and (not v or any(not s for s in v))):
            raise ValueError("value must be a non-empty string or list of non-empty strings")
        return v


class NotContainsAssertion(ContainsAssertion):
    type: Literal["not_contains"]  # type: ignore[assignment]


class RegexAssertion(_TextBase):
    type: Literal["regex"]
    pattern: str = Field(min_length=1, max_length=2000)
    flags: str = Field(default="", pattern="^[imsx]*$")
    case_sensitive: bool = True

    @field_validator("pattern")
    @classmethod
    def _compiles(cls, v: str) -> str:
        try:
            re.compile(v)
        except re.error as exc:
            raise ValueError(f"invalid regular expression: {exc}") from exc
        return v


class JsonValidAssertion(_Base):
    type: Literal["json_valid"]
    # When true, a ```json fenced block is accepted; by default the raw output must be JSON.
    allow_code_fence: bool = False


class JsonSchemaAssertion(_Base):
    type: Literal["json_schema"]
    json_schema: dict[str, Any] = Field(alias="schema")
    allow_code_fence: bool = False

    model_config = {"populate_by_name": True}

    @field_validator("json_schema")
    @classmethod
    def _valid_schema(cls, v: dict[str, Any]) -> dict[str, Any]:
        try:
            Draft202012Validator.check_schema(v)
        except SchemaError as exc:
            raise ValueError(f"invalid JSON Schema: {exc.message}") from exc
        return v


class LatencyAssertion(_Base):
    type: Literal["latency_ms"]
    max: float = Field(gt=0)


class TokenCountAssertion(_Base):
    type: Literal["token_count"]
    max: int = Field(gt=0)
    scope: Literal["total", "prompt", "completion"] = "total"


class CostAssertion(_Base):
    type: Literal["cost_usd"]
    max: float = Field(gt=0)


class LengthAssertion(_Base):
    type: Literal["length"]
    min: int | None = Field(default=None, ge=0)
    max: int | None = Field(default=None, ge=0)
    unit: Literal["chars", "words", "tokens"] = "chars"

    @model_validator(mode="after")
    def _bounds(self) -> "LengthAssertion":
        if self.min is None and self.max is None:
            raise ValueError("length needs min, max or both")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("min must be less than or equal to max")
        return self


class SimilarityAssertion(_Base):
    type: Literal["semantic_similarity"]
    reference: str = Field(min_length=1)
    threshold: float = Field(default=0.75, ge=0, le=1)
    method: Literal["lexical", "embedding"] = "lexical"


class JudgeAssertion(_Base):
    type: Literal["llm_judge"]
    rubric: str = Field(min_length=1, max_length=8000)
    model: str = Field(min_length=1, max_length=100, description="Name of the model target that acts as judge")
    threshold: float = Field(default=0.7, ge=0, le=1)


AssertionSpec = Annotated[
    ExactAssertion
    | ContainsAssertion
    | NotContainsAssertion
    | RegexAssertion
    | JsonValidAssertion
    | JsonSchemaAssertion
    | LatencyAssertion
    | TokenCountAssertion
    | CostAssertion
    | LengthAssertion
    | SimilarityAssertion
    | JudgeAssertion,
    Field(discriminator="type"),
]
ASSERTION_LIST: TypeAdapter[list[AssertionSpec]] = TypeAdapter(list[AssertionSpec])
ASSERTION_TYPES = (
    "exact",
    "contains",
    "not_contains",
    "regex",
    "json_valid",
    "json_schema",
    "latency_ms",
    "token_count",
    "cost_usd",
    "length",
    "semantic_similarity",
    "llm_judge",
)


def parse_assertions(raw: list[dict[str, Any]]) -> list[AssertionSpec]:
    return ASSERTION_LIST.validate_python(raw)


class AssertionResult(BaseModel):
    type: str
    name: str
    passed: bool
    score: float = Field(ge=0, le=1)
    message: str
    weight: float = 1.0


class OutputMetrics(BaseModel):
    latency_ms: float
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float


JudgeFn = Callable[[str, str, str], Awaitable[float]]
"""(judge model name, rubric, output) -> score in [0, 1]."""
EmbedFn = Callable[[list[str]], Awaitable[list[list[float]]]]

_FENCE = re.compile(r"^\s*```(?:json|JSON)?\s*\n(.*?)\n?```\s*$", re.S)


def strip_code_fence(text: str) -> str:
    m = _FENCE.match(text)
    return m.group(1) if m else text


def parse_json(text: str, allow_code_fence: bool = False) -> tuple[bool, Any, str]:
    candidate = strip_code_fence(text) if allow_code_fence else text
    try:
        return True, json.loads(candidate), ""
    except ValueError as exc:
        if _FENCE.match(text) and not allow_code_fence:
            return False, None, "invalid JSON: output is wrapped in a markdown code fence"
        return False, None, f"invalid JSON: {exc}"


def json_path(value: Any, path: str) -> tuple[bool, Any]:
    current = value
    for part in [p for p in re.split(r"\.|\[(\d+)\]", path) if p]:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.lstrip("-").isdigit() and -len(current) <= int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _label(spec: AssertionSpec) -> str:
    if spec.name:
        return spec.name
    target = f" @ {spec.path}" if isinstance(spec, _TextBase) and spec.path else ""
    if isinstance(spec, ExactAssertion):
        return f"exact{target} = {spec.value!r}"
    if isinstance(spec, NotContainsAssertion):
        return f"not_contains{target} {spec.value!r}"
    if isinstance(spec, ContainsAssertion):
        return f"contains{target} {spec.value!r}"
    if isinstance(spec, RegexAssertion):
        return f"regex{target} /{spec.pattern}/{spec.flags}"
    if isinstance(spec, LatencyAssertion):
        return f"latency ≤ {spec.max:g} ms"
    if isinstance(spec, TokenCountAssertion):
        return f"{spec.scope} tokens ≤ {spec.max}"
    if isinstance(spec, CostAssertion):
        return f"cost ≤ ${spec.max:g}"
    if isinstance(spec, LengthAssertion):
        lo = "" if spec.min is None else f"{spec.min} ≤ "
        hi = "" if spec.max is None else f" ≤ {spec.max}"
        return f"{lo}{spec.unit}{hi}"
    if isinstance(spec, SimilarityAssertion):
        return f"similarity ≥ {spec.threshold:g}"
    if isinstance(spec, JudgeAssertion):
        return f"judge ({spec.model}) ≥ {spec.threshold:g}"
    return spec.type


def _result(spec: AssertionSpec, passed: bool, message: str, score: float | None = None) -> AssertionResult:
    s = (1.0 if passed else 0.0) if score is None else round(max(0.0, min(1.0, score)), 4)
    return AssertionResult(type=spec.type, name=_label(spec), passed=passed, score=s, message=message, weight=spec.weight)


def _subject(spec: _TextBase, output: str) -> tuple[str | None, str]:
    if not spec.path:
        return output, ""
    ok, data, _ = parse_json(output, allow_code_fence=False)
    if not ok:
        return None, f"cannot read '{spec.path}': output is not valid JSON"
    found, value = json_path(data, spec.path)
    if not found:
        return None, f"path '{spec.path}' not found in JSON output"
    return _as_text(value), ""


async def evaluate(
    spec: AssertionSpec,
    output: str,
    metrics: OutputMetrics,
    judge: JudgeFn | None = None,
    embed: EmbedFn | None = None,
) -> AssertionResult:
    if isinstance(spec, _TextBase):
        subject, err = _subject(spec, output)
        if subject is None:
            return _result(spec, False, err)
        fold = (lambda s: s) if spec.case_sensitive else str.casefold
        if isinstance(spec, ExactAssertion):
            actual = subject.strip() if spec.trim else subject
            expected = spec.value.strip() if spec.trim else spec.value
            ok = fold(actual) == fold(expected)
            return _result(spec, ok, "matches" if ok else f"expected {expected!r}, got {actual[:200]!r}")
        if isinstance(spec, ContainsAssertion):  # also NotContainsAssertion
            needles = [spec.value] if isinstance(spec.value, str) else spec.value
            present = [n for n in needles if fold(n) in fold(subject)]
            if isinstance(spec, NotContainsAssertion):
                ok = not present
                return _result(spec, ok, "none of the forbidden strings found" if ok else f"found forbidden {present!r}")
            missing = [n for n in needles if n not in present]
            return _result(spec, not missing, "all strings found" if not missing else f"missing {missing!r}", len(present) / len(needles))
        if isinstance(spec, RegexAssertion):
            flags = 0
            for ch, flag in (("i", re.I), ("m", re.M), ("s", re.S), ("x", re.X)):
                if ch in spec.flags or (ch == "i" and not spec.case_sensitive):
                    flags |= flag
            ok = re.search(spec.pattern, subject, flags) is not None
            return _result(spec, ok, "pattern matched" if ok else "pattern did not match")
    if isinstance(spec, JsonValidAssertion):
        ok, _, err = parse_json(output, spec.allow_code_fence)
        return _result(spec, ok, "valid JSON" if ok else err)
    if isinstance(spec, JsonSchemaAssertion):
        ok, data, err = parse_json(output, spec.allow_code_fence)
        if not ok:
            return _result(spec, False, err)
        errors = sorted(Draft202012Validator(spec.json_schema).iter_errors(data), key=lambda e: list(e.absolute_path))
        if not errors:
            return _result(spec, True, "matches schema")
        first = errors[0]
        where = "/".join(str(p) for p in first.absolute_path) or "(root)"
        more = f" (+{len(errors) - 1} more)" if len(errors) > 1 else ""
        return _result(spec, False, f"{where}: {first.message}{more}")
    if isinstance(spec, LatencyAssertion):
        ok = metrics.latency_ms <= spec.max
        return _result(spec, ok, f"{metrics.latency_ms:.0f} ms {'≤' if ok else '>'} {spec.max:g} ms")
    if isinstance(spec, TokenCountAssertion):
        tokens = {
            "total": metrics.prompt_tokens + metrics.completion_tokens,
            "prompt": metrics.prompt_tokens,
            "completion": metrics.completion_tokens,
        }[spec.scope]
        ok = tokens <= spec.max
        return _result(spec, ok, f"{tokens} {spec.scope} tokens {'≤' if ok else '>'} {spec.max}")
    if isinstance(spec, CostAssertion):
        ok = metrics.cost_usd <= spec.max
        return _result(spec, ok, f"${metrics.cost_usd:.6f} {'≤' if ok else '>'} ${spec.max:g}")
    if isinstance(spec, LengthAssertion):
        size = len(output) if spec.unit == "chars" else len(output.split()) if spec.unit == "words" else count_tokens(output)
        ok = (spec.min is None or size >= spec.min) and (spec.max is None or size <= spec.max)
        return _result(spec, ok, f"{size} {spec.unit}" + ("" if ok else " is out of bounds"))
    if isinstance(spec, SimilarityAssertion):
        if spec.method == "embedding":
            if embed is None:
                return _result(spec, False, "embedding similarity requested but no embeddings model is configured (EMBEDDINGS_MODEL)")
            vectors = await embed([output, spec.reference])
            score = cosine(vectors[0], vectors[1])
        else:
            score = lexical_similarity(output, spec.reference)
        ok = score >= spec.threshold
        return _result(spec, ok, f"similarity {score:.3f} {'≥' if ok else '<'} {spec.threshold:g}", score)
    if isinstance(spec, JudgeAssertion):
        if judge is None:
            return _result(spec, False, "no judge available")
        try:
            score = await judge(spec.model, spec.rubric, output)
        except Exception as exc:
            return _result(spec, False, f"judge failed: {exc}")
        ok = score >= spec.threshold
        return _result(spec, ok, f"judge score {score:.2f} {'≥' if ok else '<'} {spec.threshold:g}", score)
    raise AssertionError(f"unhandled assertion type {spec.type}")  # pragma: no cover


JUDGE_SYSTEM = (
    "You are a strict evaluator. Score the OUTPUT against every criterion in the RUBRIC. "
    'Reply with only a JSON object: {"score": <number between 0 and 1>, "reasoning": "<one sentence>"}.'
)


def judge_messages(rubric: str, output: str) -> tuple[str, str]:
    return JUDGE_SYSTEM, f"<rubric>\n{rubric}\n</rubric>\n\n<output>\n{output}\n</output>"


def parse_judge_score(text: str) -> float:
    """Accepts `{"score": 0.8}`, `{"score": 8}` (out of 10), a bare number, or PASS/FAIL."""
    ok, data, _ = parse_json(text.strip(), allow_code_fence=True)
    raw: Any = data.get("score") if ok and isinstance(data, dict) else None
    if raw is None:
        upper = text.strip().upper()
        if upper.startswith("PASS"):
            return 1.0
        if upper.startswith("FAIL"):
            return 0.0
        m = re.search(r"-?\d+(?:\.\d+)?", text)
        if not m:
            raise ValueError(f"judge reply has no score: {text[:120]!r}")
        raw = float(m.group(0))
    score = float(raw)
    if score > 1:
        score = score / 10 if score <= 10 else score / 100
    return max(0.0, min(1.0, score))
