"""Built-in deterministic local models.

They genuinely compute their outputs from the prompt (no canned answers), so prompt changes and
"model version" changes produce real, reproducible differences. Each behaviour also simulates the
operational side of a hosted model: latency (actually slept, so timeouts are real), transient
errors (deterministic per input and attempt, so retries can recover) and token usage.

Conventions the models understand:
- Text inside `<input>...</input>` is the payload; otherwise the last user message is used.
- `Labels: a, b, c` restricts the classifier's label set.
- `Fields: a, b` selects the extractor's output keys.
- Any message mentioning "JSON" asks the classifier for a JSON object instead of a bare label.
"""

import asyncio
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter

from promptsuite.engine.providers.base import CompletionRequest, CompletionResult, ProviderError
from promptsuite.engine.templating import Message
from promptsuite.engine.tokens import count_message_tokens, count_tokens


class _Common(BaseModel):
    latency_ms: int = Field(default=80, ge=0, le=60_000)
    latency_jitter_ms: int = Field(default=0, ge=0, le=60_000)
    error_rate: float = Field(default=0.0, ge=0, le=1)
    error_kind: Literal["rate_limit", "server_error"] = "rate_limit"
    seed: str = Field(default="", max_length=64)


class EchoConfig(_Common):
    behaviour: Literal["echo"] = "echo"
    prefix: str = ""
    suffix: str = ""
    max_words: int | None = Field(default=None, ge=1)
    transform: Literal["none", "upper", "lower"] = "none"


class ClassifierConfig(_Common):
    behaviour: Literal["keyword-classifier"] = "keyword-classifier"
    labels: dict[str, list[str]] = Field(min_length=1)
    default_label: str = "other"
    output: Literal["auto", "label", "json"] = "auto"
    include_rationale: bool = False


class ExtractorConfig(_Common):
    behaviour: Literal["json-extractor"] = "json-extractor"
    default_fields: list[str] = Field(default_factory=lambda: ["order_id", "email", "amount", "currency"])
    amount_as_string: bool = False
    # Fraction of inputs (chosen deterministically) whose JSON is wrapped in a markdown code fence.
    code_fence_rate: float = Field(default=0.0, ge=0, le=1)
    indent: int | None = Field(default=None, ge=0, le=8)


class JudgeConfig(_Common):
    behaviour: Literal["rubric-judge"] = "rubric-judge"
    # Share of a criterion's key terms that must appear in the output for it to count as met.
    term_threshold: float = Field(default=0.5, gt=0, le=1)


LocalConfig = Annotated[EchoConfig | ClassifierConfig | ExtractorConfig | JudgeConfig, Field(discriminator="behaviour")]
_LOCAL_CONFIG: TypeAdapter[EchoConfig | ClassifierConfig | ExtractorConfig | JudgeConfig] = TypeAdapter(LocalConfig)


def parse_local_config(config: dict[str, Any]) -> EchoConfig | ClassifierConfig | ExtractorConfig | JudgeConfig:
    return _LOCAL_CONFIG.validate_python(config)


def unit_hash(*parts: object) -> float:
    """Deterministic pseudo-random number in [0, 1) derived from the parts."""
    digest = hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


_INPUT_TAG = re.compile(r"<input>(.*?)</input>", re.S | re.I)
_LABELS_LINE = re.compile(r"^\s*labels?\s*:\s*(.+)$", re.I | re.M)
_FIELDS_LINE = re.compile(r"^\s*fields?\s*:\s*(.+)$", re.I | re.M)


def _last_user(messages: list[Message]) -> str:
    for m in reversed(messages):
        if m.role == "user":
            return m.content
    return messages[-1].content if messages else ""


def focus_text(messages: list[Message]) -> str:
    joined = "\n".join(m.content for m in messages)
    tagged = _INPUT_TAG.findall(joined)
    return "\n".join(t.strip() for t in tagged) if tagged else _last_user(messages).strip()


def _directive_list(pattern: re.Pattern[str], messages: list[Message]) -> list[str] | None:
    # Directives are read from the instructions, never from the payload inside <input> tags.
    for m in messages:
        match = pattern.search(_INPUT_TAG.sub("", m.content))
        if match:
            items = [i.strip().strip(".").lower() for i in re.split(r"[,|/]", match.group(1))]
            return [i for i in items if i]
    return None


def _contains_term(text: str, term: str) -> int:
    return len(re.findall(rf"(?<![\w]){re.escape(term.lower())}(?![\w])", text))


# ---------------------------------------------------------------- behaviours


def run_echo(cfg: EchoConfig, messages: list[Message]) -> str:
    text = _last_user(messages).strip()
    if cfg.max_words is not None:
        text = " ".join(text.split()[: cfg.max_words])
    if cfg.transform == "upper":
        text = text.upper()
    elif cfg.transform == "lower":
        text = text.lower()
    return f"{cfg.prefix}{text}{cfg.suffix}"


def run_classifier(cfg: ClassifierConfig, messages: list[Message]) -> str:
    text = focus_text(messages).lower()
    allowed = _directive_list(_LABELS_LINE, messages)
    labels = [label for label in cfg.labels if allowed is None or label.lower() in allowed]
    scores: dict[str, int] = {}
    matched: dict[str, list[str]] = {}
    for label in labels:
        hits = [kw for kw in cfg.labels[label] if _contains_term(text, kw)]
        scores[label] = sum(_contains_term(text, kw) for kw in hits)
        matched[label] = hits
    total = sum(scores.values())
    if total == 0:
        fallback = cfg.default_label
        if allowed is not None and fallback.lower() not in allowed:
            fallback = allowed[-1]
        label, confidence = fallback, 0.0
    else:
        label = max(labels, key=lambda name: (scores[name], -labels.index(name)))
        confidence = round(scores[label] / total, 2)
    wants_json = cfg.output == "json" or (
        cfg.output == "auto" and any("json" in m.content.lower() for m in messages if m.role != "assistant")
    )
    if not wants_json:
        return label
    payload: dict[str, Any] = {"label": label, "confidence": confidence}
    if cfg.include_rationale:
        hits = matched.get(label, [])
        payload["rationale"] = f"Matched keywords: {', '.join(hits)}." if hits else "No keywords matched; using the default label."
    return json.dumps(payload)


_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_ORDER = re.compile(r"\b([A-Z]{2,5}-\d{3,10})\b")
_AMOUNT = re.compile(
    r"(?P<sym>[$€£₹])\s?(?P<num>\d[\d,]*(?:\.\d+)?)|(?P<num2>\d[\d,]*(?:\.\d+)?)\s?(?P<code>USD|EUR|GBP|INR)\b",
    re.I,
)
_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR"}
_PHONE = re.compile(r"\+?\d[\d\s().-]{7,}\d")
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_NAME = re.compile(r"(?:my name is|name:|regards,|thanks,)\s+([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)", re.I)


def _extract_amount(text: str) -> tuple[float | None, str | None]:
    match = _AMOUNT.search(text)
    if not match:
        return None, None
    raw = (match.group("num") or match.group("num2") or "").replace(",", "")
    try:
        value = float(Decimal(raw))
    except InvalidOperation:
        return None, None
    currency = _SYMBOLS.get(match.group("sym") or "") or (match.group("code") or "").upper() or None
    return value, currency


def run_extractor(cfg: ExtractorConfig, messages: list[Message]) -> str:
    text = focus_text(messages)
    fields = _directive_list(_FIELDS_LINE, messages) or cfg.default_fields
    amount, currency = _extract_amount(text)
    found: dict[str, Any] = {}
    for name in fields:
        key = name.replace(" ", "_")
        value: Any = None
        if key == "email":
            m = _EMAIL.search(text)
            value = m.group(0).lower() if m else None
        elif key == "order_id":
            m = _ORDER.search(text)
            value = m.group(1) if m else None
        elif key == "amount":
            value = (f"{amount:.2f}" if cfg.amount_as_string else amount) if amount is not None else None
        elif key == "currency":
            value = currency
        elif key == "phone":
            m = _PHONE.search(text)
            value = re.sub(r"[\s().-]", "", m.group(0)) if m else None
        elif key == "date":
            m = _DATE.search(text)
            value = m.group(0) if m else None
        elif key in ("name", "customer_name"):
            m = _NAME.search(text)
            value = m.group(1) if m else None
        found[key] = value
    body = json.dumps(found, indent=cfg.indent, ensure_ascii=False)
    if cfg.code_fence_rate and unit_hash(cfg.seed, "fence", text) < cfg.code_fence_rate:
        body = f"```json\n{body}\n```"
    return body


_RUBRIC = re.compile(r"<rubric>(.*?)</rubric>", re.S | re.I)
_OUTPUT = re.compile(r"<output>(.*?)</output>", re.S | re.I)
_CRITERION = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.+)$", re.M)
_STOP = frozenset(
    [
        "the",
        "a",
        "an",
        "and",
        "or",
        "but",
        "must",
        "should",
        "will",
        "would",
        "could",
        "with",
        "without",
        "from",
        "that",
        "this",
        "those",
        "these",
        "into",
        "onto",
        "about",
        "mention",
        "mentions",
        "response",
        "answer",
        "reply",
        "output",
        "include",
        "includes",
        "including",
        "politely",
        "polite",
        "clearly",
        "tone",
    ]
)


def run_judge(cfg: JudgeConfig, messages: list[Message]) -> str:
    joined = "\n".join(m.content for m in messages)
    rubric_m, output_m = _RUBRIC.search(joined), _OUTPUT.search(joined)
    rubric = rubric_m.group(1) if rubric_m else ""
    output = (output_m.group(1) if output_m else _last_user(messages)).lower()
    criteria = [c.strip() for c in _CRITERION.findall(rubric)] or [line.strip() for line in rubric.splitlines() if line.strip()]
    if not criteria:
        return json.dumps({"score": 0.0, "reasoning": "The rubric contained no criteria."})
    met: list[str] = []
    missed: list[str] = []
    for criterion in criteria:
        quoted = re.findall(r"\"([^\"]+)\"|'([^']+)'", criterion)
        terms = [a or b for a, b in quoted]
        if terms:
            ok = all(_contains_term(output, t) for t in terms)
        else:
            words = [w for w in re.findall(r"[a-z0-9]+", criterion.lower()) if len(w) >= 4 and w not in _STOP]
            ok = bool(words) and sum(1 for w in words if w in output) / len(words) >= cfg.term_threshold
        (met if ok else missed).append(criterion)
    score = round(len(met) / len(criteria), 4)
    reasoning = f"{len(met)}/{len(criteria)} criteria met."
    if missed:
        reasoning += " Missing: " + "; ".join(missed)
    return json.dumps({"score": score, "reasoning": reasoning})


def _truncate_tokens(text: str, max_tokens: int) -> str:
    used = 0
    for match in re.finditer(r"\w+|[^\w\s]", text):
        used += count_tokens(match.group(0))
        if used > max_tokens:
            return text[: match.start()].rstrip()
    return text


class LocalProvider:
    """Runs one of the built-in behaviours as if it were a hosted model."""

    def __init__(self, provider_model: str, config: dict[str, Any]) -> None:
        self.provider_model = provider_model
        self.config = parse_local_config(config)

    async def complete(self, request: CompletionRequest) -> CompletionResult:
        cfg = self.config
        joined = "\n".join(m.content for m in request.messages)
        u = unit_hash(cfg.seed, self.provider_model, joined)
        delay_ms = cfg.latency_ms + (2 * u - 1) * cfg.latency_jitter_ms
        await asyncio.sleep(max(0.0, delay_ms) / 1000)
        if cfg.error_rate and unit_hash(cfg.seed, "error", joined, request.attempt) < cfg.error_rate:
            if cfg.error_kind == "rate_limit":
                raise ProviderError("Simulated rate limit (429)", retryable=True, status_code=429, retry_after_s=0.05, kind="rate_limit")
            raise ProviderError("Simulated upstream error (503)", retryable=True, status_code=503, kind="server_error")
        if isinstance(cfg, EchoConfig):
            text = run_echo(cfg, request.messages)
        elif isinstance(cfg, ClassifierConfig):
            text = run_classifier(cfg, request.messages)
        elif isinstance(cfg, ExtractorConfig):
            text = run_extractor(cfg, request.messages)
        else:
            text = run_judge(cfg, request.messages)
        finish = "stop"
        if request.max_tokens is not None and count_tokens(text) > request.max_tokens:
            text, finish = _truncate_tokens(text, request.max_tokens), "length"
        return CompletionResult(
            text=text,
            prompt_tokens=count_message_tokens(m.content for m in request.messages),
            completion_tokens=count_tokens(text),
            finish_reason=finish,
        )

    async def aclose(self) -> None:
        return None
