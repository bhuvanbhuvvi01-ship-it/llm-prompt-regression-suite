"""Thin client for the PromptSuite REST API (used by `promptsuite run --api-url`)."""

import time
from typing import Any

import httpx

from promptsuite.engine.results import RunSnapshot

TERMINAL = {"completed", "failed", "cancelled"}


class ApiClientError(Exception):
    pass


class ApiClient:
    def __init__(self, base_url: str, token: str | None, *, timeout_s: float = 30.0, transport: httpx.BaseTransport | None = None) -> None:
        headers = {"accept": "application/json", "user-agent": "promptsuite-cli"}
        if token:
            headers["authorization"] = f"Bearer {token}"
        self._client = httpx.Client(base_url=base_url.rstrip("/"), headers=headers, timeout=timeout_s, transport=transport)

    def close(self) -> None:
        self._client.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._client.request(method, f"/api{path}", **kwargs)
        except httpx.HTTPError as exc:
            raise ApiClientError(f"cannot reach the PromptSuite API: {exc}") from exc
        if response.status_code >= 400:
            try:
                err = response.json().get("error", {})
                details = err.get("details") or []
                detail = f" ({details[0].get('path')}: {details[0].get('message')})" if details else ""
                message = f"{err.get('code', 'HTTP_ERROR')}: {err.get('message', response.text)}{detail}"
            except ValueError:
                message = response.text[:300]
            raise ApiClientError(f"{method} {path} failed with HTTP {response.status_code}: {message}")
        return response.json()

    def suite(self, slug: str) -> dict[str, Any]:
        return dict(self._request("GET", f"/suites/{slug}")["suite"])

    def start_run(self, slug: str, body: dict[str, Any]) -> dict[str, Any]:
        return dict(self._request("POST", f"/suites/{slug}/runs", json=body)["run"])

    def run(self, run_id: str) -> dict[str, Any]:
        return dict(self._request("GET", f"/runs/{run_id}")["run"])

    def snapshot(self, run_id: str) -> RunSnapshot:
        return RunSnapshot.model_validate(self._request("GET", f"/runs/{run_id}/snapshot"))

    def wait(self, run_id: str, timeout_s: float, poll_s: float = 1.0, on_progress: Any = None) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_s
        while True:
            run = self.run(run_id)
            if on_progress is not None:
                on_progress(run)
            if run["status"] in TERMINAL:
                return run
            if time.monotonic() > deadline:
                raise ApiClientError(f"run {run_id} did not finish within {timeout_s:.0f}s (status: {run['status']})")
            time.sleep(poll_s)
