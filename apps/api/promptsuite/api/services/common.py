from typing import Any

from pydantic import BaseModel
from pydantic.alias_generators import to_camel


def camelize(value: Any) -> Any:
    """Recursively converts dict keys to camelCase. Only used on engine-generated structures, never on user documents."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    if isinstance(value, dict):
        return {to_camel(k) if isinstance(k, str) else k: camelize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [camelize(v) for v in value]
    return value


def paged(items: list[Any], page: int, page_size: int, total: int) -> dict[str, Any]:
    return {"data": items, "page": page, "pageSize": page_size, "total": total, "totalPages": max(1, -(-total // page_size))}
