"""Fixed-window rate limiting per client and route group.

Counters live in process memory: the deployment runs a single API service (the worker is embedded),
so no Redis is needed. Behind several replicas each replica enforces the limit independently.
"""

import threading
import time
from collections.abc import Callable

from fastapi import Request

from promptsuite.api.errors import AppError

_lock = threading.Lock()
_windows: dict[str, tuple[int, int]] = {}


def reset() -> None:
    with _lock:
        _windows.clear()


def client_key(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer ") and len(auth) > 20:
        # Token-authenticated clients (CI) are limited per token, not per shared runner IP.
        return "tok:" + auth[-16:]
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return "ip:" + forwarded.split(",")[0].strip()
    return "ip:" + (request.client.host if request.client else "unknown")


def hit(key: str, limit: int, now: float | None = None) -> tuple[bool, int, int]:
    """Counts one request. Returns (allowed, remaining, seconds until the window resets)."""
    t = time.time() if now is None else now
    window = int(t // 60)
    with _lock:
        if len(_windows) > 50_000:  # drop stale windows
            for k in [k for k, (w, _) in _windows.items() if w < window]:
                del _windows[k]
        w, count = _windows.get(key, (window, 0))
        count = count + 1 if w == window else 1
        _windows[key] = (window, count)
    return count <= limit, max(0, limit - count), 60 - int(t % 60)


def rate_limit(scope: str, limit: Callable[[], int]) -> Callable[[Request], None]:
    def dependency(request: Request) -> None:
        allowed, _, retry = hit(f"{scope}:{client_key(request)}", limit())
        if not allowed:
            raise AppError(429, "RATE_LIMITED", f"Too many requests; retry in {retry}s", {"retryAfter": retry})

    return dependency
