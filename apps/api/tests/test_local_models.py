"""Built-in deterministic local models."""

import json

import pytest
from pydantic import ValidationError

from promptsuite.engine.providers.base import CompletionRequest, ProviderError
from promptsuite.engine.providers.local import LocalProvider, focus_text, parse_local_config, unit_hash
from promptsuite.engine.templating import Message

LABELS = {"billing": ["refund", "invoice"], "shipping": ["package", "delivery"], "other": ["suggestion"]}


def req(system: str | None, user: str, attempt: int = 1, max_tokens: int | None = None) -> CompletionRequest:
    msgs = ([Message(role="system", content=system)] if system else []) + [Message(role="user", content=user)]
    return CompletionRequest(model="m", messages=msgs, attempt=attempt, max_tokens=max_tokens)


def provider(**config: object) -> LocalProvider:
    return LocalProvider("test-model", {"latency_ms": 0, **config})


async def test_echo_transforms() -> None:
    p = provider(behaviour="echo", prefix=">> ", max_words=3, transform="upper")
    r = await p.complete(req("ignored", "one two three four"))
    assert r.text == ">> ONE TWO THREE" and r.finish_reason == "stop"
    assert r.prompt_tokens > 0 and r.completion_tokens > 0 and not r.usage_estimated


async def test_classifier_label_json_and_label_directive() -> None:
    p = provider(behaviour="keyword-classifier", labels=LABELS)
    assert (await p.complete(req("Classify.", "<input>I want a refund for the invoice</input>"))).text == "billing"
    out = json.loads((await p.complete(req("Respond in JSON.", "<input>my package delivery is late</input>"))).text)
    assert out == {"label": "shipping", "confidence": 1.0}
    # A `Labels:` directive restricts the label set; with no remaining match it falls back.
    restricted = await p.complete(req("Labels: billing, other", "<input>my package is late</input>"))
    assert restricted.text == "other"
    # Keywords inside the instructions (outside <input>) do not count.
    assert (await p.complete(req("Mention refund policy.", "<input>suggestion: dark mode</input>"))).text == "other"


async def test_classifier_rationale_and_confidence_split() -> None:
    p = provider(behaviour="keyword-classifier", labels=LABELS, output="json", include_rationale=True)
    out = json.loads((await p.complete(req(None, "refund my package"))).text)
    assert out["label"] == "billing" and out["confidence"] == 0.5 and "refund" in out["rationale"]


async def test_classifier_word_boundaries() -> None:
    p = provider(behaviour="keyword-classifier", labels={"account": ["account"], "other": ["x"]}, default_label="other")
    assert (await p.complete(req(None, "Accounting needs it"))).text == "other"


async def test_extractor_fields_and_variants() -> None:
    p = provider(behaviour="json-extractor")
    text = "Order AC-10293 was $49.99, email Maria@Example.com, phone +1 (555) 010-9999 on 2026-11-02"
    out = json.loads((await p.complete(req("Fields: order_id, email, amount, currency, phone, date, name", f"<input>{text}</input>"))).text)
    assert out == {
        "order_id": "AC-10293",
        "email": "maria@example.com",
        "amount": 49.99,
        "currency": "USD",
        "phone": "+15550109999",
        "date": "2026-11-02",
        "name": None,
    }
    euro = json.loads((await p.complete(req(None, "refund 1,200.50 EUR please"))).text)
    assert euro["amount"] == 1200.5 and euro["currency"] == "EUR" and euro["order_id"] is None

    buggy = provider(behaviour="json-extractor", amount_as_string=True, code_fence_rate=1.0)
    raw = (await buggy.complete(req(None, "paid £15.50"))).text
    assert raw.startswith("```json\n") and json.loads(raw[8:-4])["amount"] == "15.50"


async def test_judge_scores_rubric_criteria() -> None:
    p = provider(behaviour="rubric-judge")
    rubric = '- Greets the customer by name "Priya"\n- States the response time "24 hours"\n- Includes reference "T-1"'
    out = json.loads(
        (await p.complete(req("judge", f"<rubric>\n{rubric}\n</rubric>\n<output>\nHi Priya, within 24 hours.\n</output>"))).text
    )
    assert out["score"] == pytest.approx(0.6667, abs=1e-3) and "T-1" in out["reasoning"]
    unquoted = json.loads(
        (await p.complete(req(None, "<rubric>- apologises for the delay</rubric><output>We apologise for the delay.</output>"))).text
    )
    assert unquoted["score"] == 1.0
    empty = json.loads((await p.complete(req(None, "<rubric></rubric><output>x</output>"))).text)
    assert empty["score"] == 0.0


async def test_deterministic_errors_vary_by_attempt() -> None:
    p = provider(behaviour="echo", error_rate=0.5, error_kind="server_error", seed="s")
    outcomes = []
    for attempt in range(1, 9):
        try:
            await p.complete(req(None, "same input", attempt=attempt))
            outcomes.append("ok")
        except ProviderError as exc:
            assert exc.retryable and exc.status_code == 503
            outcomes.append("err")
    assert "ok" in outcomes and "err" in outcomes
    # Same input + attempt always gives the same outcome.
    again = []
    for attempt in range(1, 9):
        try:
            await p.complete(req(None, "same input", attempt=attempt))
            again.append("ok")
        except ProviderError:
            again.append("err")
    assert again == outcomes


async def test_rate_limit_error_carries_retry_after() -> None:
    p = provider(behaviour="echo", error_rate=1.0)
    with pytest.raises(ProviderError) as exc:
        await p.complete(req(None, "x"))
    assert exc.value.status_code == 429 and exc.value.retry_after_s == 0.05


async def test_max_tokens_truncates() -> None:
    p = provider(behaviour="echo")
    r = await p.complete(req(None, "one two six ten red", max_tokens=3))
    assert r.text == "one two six" and r.finish_reason == "length" and r.completion_tokens == 3


def test_config_validation_and_helpers() -> None:
    with pytest.raises(ValidationError):
        parse_local_config({"behaviour": "nope"})
    with pytest.raises(ValidationError):
        parse_local_config({"behaviour": "keyword-classifier", "labels": {}})
    with pytest.raises(ValidationError):
        parse_local_config({"behaviour": "echo", "error_rate": 2})
    assert 0 <= unit_hash("a", 1) < 1 and unit_hash("a", 1) == unit_hash("a", 1) != unit_hash("a", 2)
    assert focus_text([Message(role="user", content="a <input>x</input> b <INPUT>y</INPUT>")]) == "x\ny"
