"""Anthropic Messages API adapter (non-streaming and server-sent-event streaming).

Target config keys: `base_url` (overrides ANTHROPIC_BASE_URL), `api_key_env` (defaults to
ANTHROPIC_API_KEY), `stream`, `default_max_tokens` (the Messages API requires max_tokens).
"""

import json
from typing import Any

import httpx

from promptsuite.engine.providers.base import CompletionRequest, CompletionResult, ProviderEnv, ProviderError
from promptsuite.engine.providers.http_common import raise_for_status, transport_error
from promptsuite.engine.tokens import count_message_tokens, count_tokens


class AnthropicProvider:
    name = "Anthropic API"

    def __init__(self, provider_model: str, config: dict[str, Any], env: ProviderEnv, client: httpx.AsyncClient | None = None) -> None:
        self.provider_model = provider_model
        self.base_url = str(config.get("base_url") or env.anthropic_base_url).rstrip("/")
        self.api_key = env.secret(config.get("api_key_env")) if config.get("api_key_env") else env.anthropic_api_key
        self.version = env.anthropic_version
        self.stream = bool(config.get("stream", False))
        self.default_max_tokens = int(config.get("default_max_tokens", 1024))
        self._client = client or httpx.AsyncClient(timeout=env.http_timeout_s)
        self._owns_client = client is None

    def _headers(self) -> dict[str, str]:
        headers = {"content-type": "application/json", "anthropic-version": self.version}
        if self.api_key:
            headers["x-api-key"] = self.api_key
        return headers

    def _body(self, request: CompletionRequest) -> dict[str, Any]:
        system = "\n\n".join(m.content for m in request.messages if m.role == "system")
        body: dict[str, Any] = {
            "model": self.provider_model,
            "max_tokens": request.max_tokens or self.default_max_tokens,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages if m.role != "system"],
        }
        if system:
            body["system"] = system
        if request.temperature is not None:
            body["temperature"] = min(request.temperature, 1.0)
        if self.stream:
            body["stream"] = True
        return body

    async def complete(self, request: CompletionRequest) -> CompletionResult:
        url = f"{self.base_url}/v1/messages"
        try:
            if self.stream:
                return await self._complete_stream(url, request)
            response = await self._client.post(url, json=self._body(request), headers=self._headers())
            raise_for_status(response, response.text, self.name)
            data = response.json()
        except httpx.HTTPError as exc:
            raise transport_error(exc, self.name) from exc
        except ValueError as exc:
            raise ProviderError(f"{self.name} returned invalid JSON", retryable=True, kind="bad_response") from exc
        text = "".join(block.get("text", "") for block in data.get("content") or [] if block.get("type") == "text")
        usage = data.get("usage") or {}
        return self._result(request, text, usage.get("input_tokens"), usage.get("output_tokens"), data.get("stop_reason"))

    async def _complete_stream(self, url: str, request: CompletionRequest) -> CompletionResult:
        parts: list[str] = []
        input_tokens: int | None = None
        output_tokens: int | None = None
        stop: str | None = None
        async with self._client.stream("POST", url, json=self._body(request), headers=self._headers()) as response:
            if response.status_code >= 400:
                raise_for_status(response, (await response.aread()).decode(errors="replace"), self.name)
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:].strip())
                except ValueError as exc:
                    raise ProviderError(f"{self.name} sent a malformed stream event", retryable=True, kind="bad_response") from exc
                kind = event.get("type")
                if kind == "message_start":
                    usage = (event.get("message") or {}).get("usage") or {}
                    input_tokens = usage.get("input_tokens", input_tokens)
                    output_tokens = usage.get("output_tokens", output_tokens)
                elif kind == "content_block_delta":
                    delta = event.get("delta") or {}
                    if delta.get("type") == "text_delta":
                        parts.append(str(delta.get("text", "")))
                elif kind == "message_delta":
                    usage = event.get("usage") or {}
                    output_tokens = usage.get("output_tokens", output_tokens)
                    stop = (event.get("delta") or {}).get("stop_reason") or stop
                elif kind == "error":
                    err = event.get("error") or {}
                    overloaded = err.get("type") in ("overloaded_error", "rate_limit_error", "api_error")
                    raise ProviderError(
                        f"{self.name} stream error: {err.get('message', 'unknown')}",
                        retryable=overloaded,
                        kind=str(err.get("type", "stream_error")),
                    )
                elif kind == "message_stop":
                    break
        return self._result(request, "".join(parts), input_tokens, output_tokens, stop)

    @staticmethod
    def _result(request: CompletionRequest, text: str, input_tokens: Any, output_tokens: Any, stop: str | None) -> CompletionResult:
        if isinstance(input_tokens, int) and isinstance(output_tokens, int):
            return CompletionResult(text=text, prompt_tokens=input_tokens, completion_tokens=output_tokens, finish_reason=stop)
        return CompletionResult(
            text=text,
            prompt_tokens=count_message_tokens(m.content for m in request.messages),
            completion_tokens=count_tokens(text),
            finish_reason=stop,
            usage_estimated=True,
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
