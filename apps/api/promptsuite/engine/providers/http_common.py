"""Shared HTTP error mapping for the remote adapters."""

import json
from typing import Any

import httpx

from promptsuite.engine.providers.base import ProviderError, parse_retry_after

RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 529})


def error_message(body: Any, fallback: str) -> str:
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict) and isinstance(err.get("message"), str):
            return str(err["message"])
        if isinstance(err, str):
            return err
        if isinstance(body.get("message"), str):
            return str(body["message"])
    return fallback


def raise_for_status(response: httpx.Response, body_text: str, provider: str) -> None:
    if response.status_code < 400:
        return
    try:
        body: Any = json.loads(body_text) if body_text else None
    except ValueError:
        body = None
    message = error_message(body, body_text[:300] or response.reason_phrase)
    retry_after = parse_retry_after(response.headers.get("retry-after"))
    if retry_after is None and response.headers.get("retry-after-ms"):
        ms = parse_retry_after(response.headers.get("retry-after-ms"))
        retry_after = ms / 1000 if ms is not None else None
    status = response.status_code
    kind = "rate_limit" if status == 429 else "overloaded" if status == 529 else "server_error" if status >= 500 else "client_error"
    raise ProviderError(
        f"{provider} returned HTTP {status}: {message}",
        retryable=status in RETRYABLE_STATUS,
        status_code=status,
        retry_after_s=retry_after,
        kind=kind,
    )


def transport_error(exc: httpx.HTTPError, provider: str) -> ProviderError:
    if isinstance(exc, httpx.TimeoutException):
        return ProviderError(f"{provider} request timed out", retryable=True, kind="timeout")
    return ProviderError(f"{provider} request failed: {exc.__class__.__name__}: {exc}", retryable=True, kind="network")
