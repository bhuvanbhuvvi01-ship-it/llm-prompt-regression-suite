"""Word-level and line-level diffs for side-by-side output and prompt-version comparison."""

import difflib
import re
from typing import Literal

from pydantic import BaseModel

_TOKEN = re.compile(r"\s+|\w+|[^\w\s]", re.UNICODE)

OpKind = Literal["equal", "insert", "delete"]


class DiffOp(BaseModel):
    op: OpKind
    text: str


class WordDiff(BaseModel):
    ops: list[DiffOp]
    similarity: float
    inserted_words: int
    deleted_words: int
    identical: bool


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text)


def _push(ops: list[DiffOp], op: OpKind, text: str) -> None:
    if not text:
        return
    if ops and ops[-1].op == op:
        ops[-1] = DiffOp(op=op, text=ops[-1].text + text)
    else:
        ops.append(DiffOp(op=op, text=text))


def word_diff(left: str, right: str) -> WordDiff:
    """Diff `left` (before) against `right` (after) at word granularity, keeping whitespace tokens.

    Adjacent operations of the same kind are merged, so the result renders directly as highlighted
    spans: `equal` text appears on both sides, `delete` only on the left, `insert` only on the right.
    """
    a, b = tokenize(left), tokenize(right)
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    opcodes = matcher.get_opcodes()
    ops: list[DiffOp] = []
    inserted = deleted = 0
    pending_del = pending_ins = ""

    def flush() -> None:
        nonlocal pending_del, pending_ins
        _push(ops, "delete", pending_del)
        _push(ops, "insert", pending_ins)
        pending_del = pending_ins = ""

    for index, (tag, i1, i2, j1, j2) in enumerate(opcodes):
        if tag == "equal":
            segment = "".join(a[i1:i2])
            # Whitespace shared between two changes belongs to the change; otherwise "a b" -> "x y"
            # renders as alternating fragments instead of one replaced phrase.
            if segment.isspace() and (pending_del or pending_ins) and index < len(opcodes) - 1:
                pending_del += segment
                pending_ins += segment
                continue
            flush()
            _push(ops, "equal", segment)
            continue
        pending_del += "".join(a[i1:i2])
        pending_ins += "".join(b[j1:j2])
        deleted += sum(1 for t in a[i1:i2] if not t.isspace())
        inserted += sum(1 for t in b[j1:j2] if not t.isspace())
    flush()
    return WordDiff(ops=ops, similarity=round(matcher.ratio(), 4), inserted_words=inserted, deleted_words=deleted, identical=left == right)


class LineDiff(BaseModel):
    op: Literal["equal", "insert", "delete"]
    text: str
    left_no: int | None
    right_no: int | None
    # Word-level ops inside a changed line, when it pairs with a line on the other side.
    words: list[DiffOp] | None = None


def line_diff(left: str, right: str) -> list[LineDiff]:
    """Line diff with intra-line word highlights for replaced lines (prompt version comparison)."""
    a, b = left.splitlines(), right.splitlines()
    out: list[LineDiff] = []
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            out.extend(LineDiff(op="equal", text=a[i1 + k], left_no=i1 + k + 1, right_no=j1 + k + 1) for k in range(i2 - i1))
            continue
        removed, added = a[i1:i2], b[j1:j2]
        paired = min(len(removed), len(added)) if tag == "replace" else 0
        for k, line in enumerate(removed):
            words = [o for o in word_diff(line, added[k]).ops if o.op != "insert"] if k < paired else None
            out.append(LineDiff(op="delete", text=line, left_no=i1 + k + 1, right_no=None, words=words))
        for k, line in enumerate(added):
            words = [o for o in word_diff(removed[k], line).ops if o.op != "delete"] if k < paired else None
            out.append(LineDiff(op="insert", text=line, left_no=None, right_no=j1 + k + 1, words=words))
    return out


def unified_diff(left: str, right: str, left_label: str = "before", right_label: str = "after") -> str:
    return "".join(
        difflib.unified_diff(left.splitlines(keepends=True), right.splitlines(keepends=True), fromfile=left_label, tofile=right_label)
    )
