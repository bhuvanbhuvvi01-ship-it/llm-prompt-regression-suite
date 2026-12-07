"""OpenAI-compatible chat completions adapter (OpenAI, Azure-style gateways, Ollama, vLLM, LM Studio).

Target config keys: `base_url` (overrides OPENAI_BASE_URL), `api_key_env` (name of the env var that
holds the key; defaults to OPENAI_API_KEY), `stream` (use server-sent events), `extra_body` (merged
into the request, e.g. `{"top_p": 0.9}`).
"""

import json
from typing import Any

import httpx

from promptsuite.engine.providers.base import CompletionRequest, CompletionResult, ProviderEnv, ProviderError
from promptsuite.engine.providers.http_common import raise_for_status, transport_error
from promptsuite.engine.tokens import count_message_tokens, count_tokens


def _content_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # content parts
        return "".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return str(content)


class OpenAICompatibleProvider:
    name = "OpenAI-compatible API"

    def __init__(self, provider_model: str, config: dict[str, Any], env: ProviderEnv, client: httpx.AsyncClient | None = None) -> None:
        self.provider_model = provider_model
        self.base_url = str(config.get("base_url") or env.openai_base_url).rstrip("/")
        self.api_key = env.secret(config.get("api_key_env")) if config.get("api_key_env") else env.openai_api_key
        self.stream = bool(config.get("stream", False))
        extra = config.get("extra_body")
        self.extra_body: dict[str, Any] = dict(extra) if isinstance(extra, dict) else {}
        self._client = client or httpx.AsyncClient(timeout=env.http_timeout_s)
        self._owns_client = client is None

    def _headers(self) -> dict[str, str]:
        headers = {"content-type": "application/json", "accept": "text/event-stream" if self.stream else "application/json"}
        if self.api_key:
            headers["authorization"] = f"Bearer {self.api_key}"
        return headers

    def _body(self, request: CompletionRequest) -> dict[str, Any]:
        body: dict[str, Any] = {
            **self.extra_body,
            "model": self.provider_model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
        }
        if request.temperature is not None:
            body["temperature"] = request.temperature
        if request.max_tokens is not None:
            body["max_tokens"] = request.max_tokens
        if self.stream:
            body["stream"] = True
            body["stream_options"] = {"include_usage": True}
        return body

    async def complete(self, request: CompletionRequest) -> CompletionResult:
        url = f"{self.base_url}/chat/completions"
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
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError(f"{self.name} returned no choices", retryable=True, kind="bad_response")
        text = _content_text((choices[0].get("message") or {}).get("content"))
        return self._result(request, text, data.get("usage"), choices[0].get("finish_reason"))

    async def _complete_stream(self, url: str, request: CompletionRequest) -> CompletionResult:
        parts: list[str] = []
        usage: dict[str, Any] | None = None
        finish: str | None = None
        async with self._client.stream("POST", url, json=self._body(request), headers=self._headers()) as response:
            if response.status_code >= 400:
                raise_for_status(response, (await response.aread()).decode(errors="replace"), self.name)
            async for line in response.aiter_lines():
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                except ValueError as exc:
                    raise ProviderError(f"{self.name} sent a malformed stream chunk", retryable=True, kind="bad_response") from exc
                if isinstance(chunk.get("error"), dict):
                    raise ProviderError(
                        f"{self.name} stream error: {chunk['error'].get('message', 'unknown')}", retryable=True, kind="stream_error"
                    )
                if chunk.get("usage"):
                    usage = chunk["usage"]
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    parts.append(_content_text(delta.get("content")))
                    finish = choice.get("finish_reason") or finish
        return self._result(request, "".join(parts), usage, finish)

    @staticmethod
    def _result(request: CompletionRequest, text: str, usage: Any, finish: str | None) -> CompletionResult:
        if isinstance(usage, dict) and isinstance(usage.get("prompt_tokens"), int) and isinstance(usage.get("completion_tokens"), int):
            return CompletionResult(
                text=text, prompt_tokens=usage["prompt_tokens"], completion_tokens=usage["completion_tokens"], finish_reason=finish
            )
        return CompletionResult(
            text=text,
            prompt_tokens=count_message_tokens(m.content for m in request.messages),
            completion_tokens=count_tokens(text),
            finish_reason=finish,
            usage_estimated=True,
        )

    async def embed(self, texts: list[str], model: str) -> list[list[float]]:
        """OpenAI-compatible `/embeddings`, used by the semantic-similarity assertion when configured."""
        try:
            response = await self._client.post(
                f"{self.base_url}/embeddings", json={"model": model, "input": texts}, headers=self._headers()
            )
            raise_for_status(response, response.text, self.name)
            data = response.json()
        except httpx.HTTPError as exc:
            raise transport_error(exc, self.name) from exc
        items = sorted(data.get("data") or [], key=lambda d: d.get("index", 0))
        if len(items) != len(texts):
            raise ProviderError(
                f"{self.name} returned {len(items)} embeddings for {len(texts)} inputs", retryable=False, kind="bad_response"
            )
        return [[float(x) for x in item["embedding"]] for item in items]

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
