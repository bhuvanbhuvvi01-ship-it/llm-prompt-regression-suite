"""Per-model pricing and cost math.

Prices are USD per one million tokens, split into input (prompt) and output (completion). Model
targets may override the defaults below; the built-in table only seeds sensible values and should
be checked against your provider's current price list.
"""

from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel, Field

_MILLION = Decimal(1_000_000)
_QUANT = Decimal("0.00000001")  # 1e-8 USD


class Pricing(BaseModel):
    input_per_mtok: Decimal = Field(default=Decimal(0), ge=0)
    output_per_mtok: Decimal = Field(default=Decimal(0), ge=0)


# Defaults for the built-in local models (simulated, so cost charts mean something offline) and a
# few common hosted models. Keys match a target's `provider_model` (exact match first, then prefix).
DEFAULT_PRICING: dict[str, Pricing] = {
    "echo-v1": Pricing(input_per_mtok=Decimal("0.10"), output_per_mtok=Decimal("0.10")),
    "keyword-classifier-v1": Pricing(input_per_mtok=Decimal("0.50"), output_per_mtok=Decimal("1.50")),
    "keyword-classifier-v2": Pricing(input_per_mtok=Decimal("0.80"), output_per_mtok=Decimal("2.40")),
    "json-extractor-v1": Pricing(input_per_mtok=Decimal("1.00"), output_per_mtok=Decimal("3.00")),
    "json-extractor-v2": Pricing(input_per_mtok=Decimal("0.60"), output_per_mtok=Decimal("1.80")),
    "rubric-judge-v1": Pricing(input_per_mtok=Decimal("0.25"), output_per_mtok=Decimal("0.50")),
    "gpt-4o-mini": Pricing(input_per_mtok=Decimal("0.15"), output_per_mtok=Decimal("0.60")),
    "gpt-4o": Pricing(input_per_mtok=Decimal("2.50"), output_per_mtok=Decimal("10.00")),
    "claude-3-5-haiku": Pricing(input_per_mtok=Decimal("0.80"), output_per_mtok=Decimal("4.00")),
    "claude-3-5-sonnet": Pricing(input_per_mtok=Decimal("3.00"), output_per_mtok=Decimal("15.00")),
}


def default_pricing(provider_model: str) -> Pricing:
    if provider_model in DEFAULT_PRICING:
        return DEFAULT_PRICING[provider_model]
    for key in sorted(DEFAULT_PRICING, key=len, reverse=True):
        if provider_model.startswith(key):
            return DEFAULT_PRICING[key]
    return Pricing()


def cost_usd(pricing: Pricing, prompt_tokens: int, completion_tokens: int) -> Decimal:
    if prompt_tokens < 0 or completion_tokens < 0:
        raise ValueError("token counts cannot be negative")
    raw = (Decimal(prompt_tokens) * pricing.input_per_mtok + Decimal(completion_tokens) * pricing.output_per_mtok) / _MILLION
    return raw.quantize(_QUANT, rounding=ROUND_HALF_UP)
