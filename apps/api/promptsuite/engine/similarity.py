"""Offline text similarity.

`lexical_similarity` blends cosine similarity over lightly-stemmed word counts (meaning-bearing
overlap) with cosine over character trigrams (robust to inflection and typos). It is a sound,
dependency-free default for regression testing paraphrase-stable outputs. For true semantic
similarity, configure an OpenAI-compatible embeddings endpoint (see `cosine`).
"""

import math
import re
from collections import Counter
from collections.abc import Sequence

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "at",
        "by",
        "from",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "it",
        "this",
        "that",
        "as",
        "your",
        "you",
        "we",
        "our",
        "i",
        "my",
        "me",
    ]
)


def _stem(word: str) -> str:
    for suffix in ("ingly", "edly", "ing", "ed", "es", "ly", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        raise ValueError("vectors must have the same dimension")
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return 0.0 if na == 0 or nb == 0 else max(0.0, min(1.0, dot / (na * nb)))


def _counter_cosine(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b[k] for k, v in a.items() if k in b)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb)


def _words(text: str) -> Counter[str]:
    return Counter(_stem(w) for w in _WORD.findall(text.lower()) if w not in _STOP)


def _trigrams(text: str) -> Counter[str]:
    norm = " ".join(_WORD.findall(text.lower()))
    padded = f"  {norm} "
    return Counter(padded[i : i + 3] for i in range(len(padded) - 2))


def lexical_similarity(a: str, b: str) -> float:
    if a.strip() == b.strip():
        return 1.0
    score = 0.6 * _counter_cosine(_words(a), _words(b)) + 0.4 * _counter_cosine(_trigrams(a), _trigrams(b))
    return round(max(0.0, min(1.0, score)), 4)
