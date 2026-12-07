"""Every assertion type: pass, fail, edge cases and spec validation."""

from typing import Any

import pytest
from pydantic import ValidationError

from promptsuite.engine.assertions import (
    ASSERTION_TYPES,
    OutputMetrics,
    evaluate,
    json_path,
    parse_assertions,
    parse_judge_score,
    strip_code_fence,
)

METRICS = OutputMetrics(latency_ms=120.0, prompt_tokens=50, completion_tokens=10, cost_usd=0.0002)


async def check(spec: dict[str, Any], output: str, metrics: OutputMetrics = METRICS, **kw: Any) -> tuple[bool, float, str]:
    (parsed,) = parse_assertions([spec])
    r = await evaluate(parsed, output, metrics, **kw)
    return r.passed, r.score, r.message


async def test_exact() -> None:
    assert (await check({"type": "exact", "value": "billing"}, "  billing\n"))[0]
    assert not (await check({"type": "exact", "value": "billing"}, "Billing"))[0]  # case-sensitive by default
    assert (await check({"type": "exact", "value": "billing", "case_sensitive": False}, "BILLING"))[0]
    ok, _, msg = await check({"type": "exact", "value": "x", "trim": False}, " x")
    assert not ok and "expected 'x'" in msg


async def test_contains_and_partial_score() -> None:
    assert (await check({"type": "contains", "value": "refund"}, "A REFUND was issued"))[0]
    ok, score, msg = await check({"type": "contains", "value": ["Priya", "T-1042", "24 hours"]}, "Hi Priya, within 24 hours")
    assert not ok and score == pytest.approx(2 / 3, abs=1e-3) and "T-1042" in msg
    assert not (await check({"type": "contains", "value": "Refund", "case_sensitive": True}, "refund"))[0]


async def test_not_contains() -> None:
    assert (await check({"type": "not_contains", "value": ["As an AI", "sorry"]}, "Here you go"))[0]
    ok, _, msg = await check({"type": "not_contains", "value": "as an ai"}, "As an AI model…")
    assert not ok and "forbidden" in msg


async def test_regex_flags() -> None:
    assert (await check({"type": "regex", "pattern": r"^T-\d{4}$"}, "T-1042"))[0]
    assert not (await check({"type": "regex", "pattern": "^hi"}, "Hi there"))[0]  # case-sensitive by default
    assert (await check({"type": "regex", "pattern": "^hi", "flags": "i"}, "Hi there"))[0]
    assert (await check({"type": "regex", "pattern": "^second", "flags": "m"}, "first\nsecond"))[0]
    assert (await check({"type": "regex", "pattern": "a.b", "flags": "s"}, "a\nb"))[0]


async def test_json_valid_and_code_fences() -> None:
    assert (await check({"type": "json_valid"}, '{"a": 1}'))[0]
    ok, _, msg = await check({"type": "json_valid"}, '```json\n{"a": 1}\n```')
    assert not ok and "code fence" in msg
    assert (await check({"type": "json_valid", "allow_code_fence": True}, '```json\n{"a": 1}\n```'))[0]
    ok, _, msg = await check({"type": "json_valid"}, "{not json")
    assert not ok and msg.startswith("invalid JSON")


SCHEMA = {
    "type": "object",
    "required": ["label", "confidence"],
    "properties": {"label": {"enum": ["billing", "other"]}, "confidence": {"type": "number", "minimum": 0, "maximum": 1}},
}


async def test_json_schema() -> None:
    assert (await check({"type": "json_schema", "schema": SCHEMA}, '{"label": "billing", "confidence": 0.9}'))[0]
    ok, _, msg = await check({"type": "json_schema", "schema": SCHEMA}, '{"label": "billing", "confidence": "high"}')
    assert not ok and msg.startswith("confidence:")
    ok, _, msg = await check({"type": "json_schema", "schema": SCHEMA}, '{"label": "nope"}')
    assert not ok and "(root)" in msg and "+1 more" in msg
    ok, _, msg = await check({"type": "json_schema", "schema": SCHEMA}, "plain text")
    assert not ok and "invalid JSON" in msg


def test_json_schema_rejects_invalid_schemas() -> None:
    with pytest.raises(ValidationError, match="invalid JSON Schema"):
        parse_assertions([{"type": "json_schema", "schema": {"type": "no-such-type"}}])


async def test_latency_tokens_cost_thresholds() -> None:
    assert (await check({"type": "latency_ms", "max": 120}, "x"))[0]
    ok, _, msg = await check({"type": "latency_ms", "max": 100}, "x")
    assert not ok and "120 ms > 100 ms" in msg
    assert (await check({"type": "token_count", "max": 60}, "x"))[0]  # total = 60
    assert not (await check({"type": "token_count", "max": 59}, "x"))[0]
    assert (await check({"type": "token_count", "max": 10, "scope": "completion"}, "x"))[0]
    assert not (await check({"type": "token_count", "max": 49, "scope": "prompt"}, "x"))[0]
    assert (await check({"type": "cost_usd", "max": 0.0002}, "x"))[0]
    assert not (await check({"type": "cost_usd", "max": 0.00019}, "x"))[0]


async def test_length_bounds() -> None:
    assert (await check({"type": "length", "min": 3, "max": 5}, "abcd"))[0]
    assert not (await check({"type": "length", "max": 3}, "abcd"))[0]
    assert (await check({"type": "length", "unit": "words", "min": 2, "max": 2}, "two words"))[0]
    assert not (await check({"type": "length", "unit": "tokens", "max": 1}, "two words"))[0]
    with pytest.raises(ValidationError, match="min, max or both"):
        parse_assertions([{"type": "length"}])
    with pytest.raises(ValidationError, match="less than or equal"):
        parse_assertions([{"type": "length", "min": 5, "max": 2}])


async def test_json_path_targets() -> None:
    out = '{"label": "billing", "items": [{"sku": "A-1"}], "n": 3}'
    assert (await check({"type": "exact", "path": "label", "value": "billing"}, out))[0]
    assert (await check({"type": "exact", "path": "items.0.sku", "value": "A-1"}, out))[0]
    assert (await check({"type": "exact", "path": "items[0].sku", "value": "A-1"}, out))[0]
    assert (await check({"type": "regex", "path": "n", "pattern": r"^\d$"}, out))[0]
    ok, _, msg = await check({"type": "exact", "path": "missing", "value": "x"}, out)
    assert not ok and "not found" in msg
    ok, _, msg = await check({"type": "contains", "path": "label", "value": "x"}, "not json")
    assert not ok and "not valid JSON" in msg
    assert json_path({"a": [1, 2]}, "a.-1") == (True, 2)
    assert json_path({"a": [1]}, "a.5") == (False, None)


async def test_semantic_similarity_lexical_and_embedding() -> None:
    ref = "Thanks for reaching out about your refund; we will reply within 24 hours."
    ok, score, _ = await check(
        {"type": "semantic_similarity", "reference": ref, "threshold": 0.6},
        "Thanks for reaching out about the refund, we reply within 24 hours.",
    )
    assert ok and score > 0.6
    assert not (await check({"type": "semantic_similarity", "reference": ref, "threshold": 0.6}, "Totally unrelated sentence."))[0]

    async def embed(texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0], [0.6, 0.8]]

    ok, score, _ = await check({"type": "semantic_similarity", "reference": ref, "method": "embedding", "threshold": 0.5}, "x", embed=embed)
    assert ok and score == pytest.approx(0.6)
    ok, _, msg = await check({"type": "semantic_similarity", "reference": ref, "method": "embedding"}, "x")
    assert not ok and "EMBEDDINGS_MODEL" in msg


async def test_llm_judge() -> None:
    calls: list[tuple[str, str, str]] = []

    async def judge(model: str, rubric: str, output: str) -> float:
        calls.append((model, rubric, output))
        return 0.8

    spec = {"type": "llm_judge", "model": "local/rubric-judge", "rubric": "- polite", "threshold": 0.7}
    ok, score, msg = await check(spec, "Hello!", judge=judge)
    assert ok and score == 0.8 and "0.80" in msg and calls == [("local/rubric-judge", "- polite", "Hello!")]
    assert not (await check({**spec, "threshold": 0.9}, "Hello!", judge=judge))[0]

    async def broken(model: str, rubric: str, output: str) -> float:
        raise RuntimeError("judge offline")

    ok, _, msg = await check(spec, "Hello!", judge=broken)
    assert not ok and "judge offline" in msg
    assert not (await check(spec, "Hello!"))[0]


def test_parse_judge_score_formats() -> None:
    assert parse_judge_score('{"score": 0.75, "reasoning": "ok"}') == 0.75
    assert parse_judge_score('```json\n{"score": 8}\n```') == 0.8  # out of 10
    assert parse_judge_score("PASS - looks good") == 1.0
    assert parse_judge_score("FAIL") == 0.0
    assert parse_judge_score("Score: 85") == 0.85  # out of 100
    with pytest.raises(ValueError):
        parse_judge_score("no idea")


def test_spec_validation_errors() -> None:
    with pytest.raises(ValidationError):
        parse_assertions([{"type": "unknown"}])
    with pytest.raises(ValidationError, match="invalid regular expression"):
        parse_assertions([{"type": "regex", "pattern": "(unclosed"}])
    with pytest.raises(ValidationError):
        parse_assertions([{"type": "contains", "value": []}])
    with pytest.raises(ValidationError):
        parse_assertions([{"type": "latency_ms", "max": 0}])
    with pytest.raises(ValidationError):
        parse_assertions([{"type": "semantic_similarity", "reference": "x", "threshold": 1.5}])


def test_all_types_are_parseable_and_listed() -> None:
    samples: list[dict[str, Any]] = [
        {"type": "exact", "value": "x"},
        {"type": "contains", "value": "x"},
        {"type": "not_contains", "value": "x"},
        {"type": "regex", "pattern": "x"},
        {"type": "json_valid"},
        {"type": "json_schema", "schema": {"type": "object"}},
        {"type": "latency_ms", "max": 1},
        {"type": "token_count", "max": 1},
        {"type": "cost_usd", "max": 1},
        {"type": "length", "max": 1},
        {"type": "semantic_similarity", "reference": "x"},
        {"type": "llm_judge", "rubric": "x", "model": "m"},
    ]
    assert [s.type for s in parse_assertions(samples)] == list(ASSERTION_TYPES)


async def test_weights_and_names() -> None:
    (spec,) = parse_assertions([{"type": "exact", "value": "a", "name": "label is a", "weight": 3}])
    r = await evaluate(spec, "a", METRICS)
    assert r.name == "label is a" and r.weight == 3


def test_strip_code_fence() -> None:
    assert strip_code_fence('```json\n{"a":1}\n```') == '{"a":1}'
    assert strip_code_fence("```\n[1]\n```") == "[1]"
    assert strip_code_fence("plain") == "plain"
