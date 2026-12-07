"""Approximate tokenizer used for local models and for budgeting when a provider reports no usage.

It splits text into word pieces and punctuation, then charges long words one extra token per
four characters beyond the first four. On English prose this lands within ~10-15% of BPE
tokenizers, which is enough for budgets and relative cost comparisons. Real providers report
exact usage, which always takes precedence.
"""

import math
import re
from collections.abc import Iterable

_PIECE = re.compile(r"\w+|[^\w\s]", re.UNICODE)
# Chat formats add a few tokens per message for role markers.
MESSAGE_OVERHEAD_TOKENS = 4


def count_tokens(text: str) -> int:
    total = 0
    for piece in _PIECE.findall(text):
        total += 1 if len(piece) <= 4 else 1 + math.ceil((len(piece) - 4) / 4)
    return total


def count_message_tokens(contents: Iterable[str]) -> int:
    items = list(contents)
    return sum(count_tokens(c) for c in items) + MESSAGE_OVERHEAD_TOKENS * len(items) + (2 if items else 0)
