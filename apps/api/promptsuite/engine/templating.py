"""Prompt templates: `{{ variable }}` placeholders with strict rendering.

Rendering is deliberately strict: a template that references a variable the test case does not
provide is an error, not an empty string, so a typo cannot silently produce a passing test.
"""

import re
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, Field

_VAR = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
# `{{{{` escapes a literal `{{` (useful for prompts that show template syntax).
_ESCAPED_OPEN = "{{{{"


class TemplateError(ValueError):
    pass


class Message(BaseModel):
    role: str = Field(pattern="^(system|user|assistant)$")
    content: str


def extract_variables(*templates: str) -> list[str]:
    """Variable names in order of first appearance across the given templates."""
    seen: dict[str, None] = {}
    for template in templates:
        for match in _VAR.finditer(template.replace(_ESCAPED_OPEN, "")):
            seen.setdefault(match.group(1), None)
    return list(seen)


def _stringify(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    if isinstance(value, int | float):
        return str(value)
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def render(template: str, variables: Mapping[str, Any]) -> str:
    missing = [name for name in extract_variables(template) if name not in variables]
    if missing:
        raise TemplateError(f"Missing template variable(s): {', '.join(missing)}")
    placeholder = "\x00LBRACE\x00"
    escaped = template.replace(_ESCAPED_OPEN, placeholder)
    rendered = _VAR.sub(lambda m: _stringify(variables[m.group(1)]), escaped)
    return rendered.replace(placeholder, "{{")


def render_messages(system_template: str | None, user_template: str, variables: Mapping[str, Any]) -> list[Message]:
    messages: list[Message] = []
    if system_template and system_template.strip():
        messages.append(Message(role="system", content=render(system_template, variables)))
    messages.append(Message(role="user", content=render(user_template, variables)))
    return messages
