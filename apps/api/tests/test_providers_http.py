"""OpenAI-compatible and Anthropic adapters against fake HTTP servers (real sockets, SSE streaming)."""

import json

import httpx
import pytest

from promptsuite.engine.executor import CaseSpec, Executor, PromptSpec, RunPolicy
from promptsuite.engine.providers import ProviderEnv, ProviderError, TargetSpec, build_provider, provider_status
from promptsuite.engine.providers.anthropic import AnthropicProvider
from promptsuite.engine.providers.base import CompletionRequest
from promptsuite.engine.providers.openai_compat import OpenAICompatibleProvider
from promptsuite.engine.templating import Message
from promptsuite.engine.tokens import count_tokens
from tests.fakes import Scripted, anthropic_reply, anthropic_stream, fake_server, openai_reply, openai_stream

REQ = CompletionRequest(
    model="ignored",
    messages=[Message(role="system", content="Be brief."), Message(role="user", content="Say hi")],
    temperature=0.2,
    max_tokens=50,
)


def env(**kw: str) -> ProviderEnv:
    return ProviderEnv.from_env({"OPENAI_API_KEY": "sk-test", "ANTHROPIC_API_KEY": "ak-test", **kw})


class TestOpenAI:
    async def test_completion_request_shape_and_usage(self) -> None:
        with fake_server() as (url, state):
            state.script.append(Scripted(body=openai_reply("hello!", 11, 7)))
            p = OpenAICompatibleProvider("gpt-test", {"base_url": url, "extra_body": {"top_p": 0.5}}, env())
            r = await p.complete(REQ)
            await p.aclose()
        assert (r.text, r.prompt_tokens, r.completion_tokens, r.finish_reason, r.usage_estimated) == ("hello!", 11, 7, "stop", False)
        body, headers = state.requests[0], state.headers[0]
        assert state.paths == ["/chat/completions"]
        assert body["model"] == "gpt-test" and body["temperature"] == 0.2 and body["max_tokens"] == 50 and body["top_p"] == 0.5
        assert body["messages"] == [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Say hi"}]
        assert headers["authorization"] == "Bearer sk-test"

    async def test_streaming_with_usage_chunk(self) -> None:
        with fake_server() as (url, state):
            state.script.append(Scripted(events=openai_stream(["Hel", "lo", " world"], 9, 4)))
            p = OpenAICompatibleProvider("gpt-test", {"base_url": url, "stream": True}, env())
            r = await p.complete(REQ)
            await p.aclose()
        assert (r.text, r.prompt_tokens, r.completion_tokens, r.finish_reason) == ("Hello world", 9, 4, "stop")
        assert state.requests[0]["stream"] is True and state.requests[0]["stream_options"] == {"include_usage": True}

    async def test_missing_usage_is_estimated(self) -> None:
        with fake_server() as (url, state):
            reply = openai_reply("estimate me")
            del reply["usage"]
            state.script.append(Scripted(body=reply))
            p = OpenAICompatibleProvider("m", {"base_url": url}, env())
            r = await p.complete(REQ)
            await p.aclose()
        assert r.usage_estimated and r.prompt_tokens > 0 and r.completion_tokens == count_tokens("estimate me")

    async def test_rate_limit_is_retryable_with_retry_after(self) -> None:
        with fake_server() as (url, state):
            state.script.append(
                Scripted(status=429, body={"error": {"message": "Rate limit reached", "type": "requests"}}, headers={"retry-after": "1.5"})
            )
            p = OpenAICompatibleProvider("m", {"base_url": url}, env())
            with pytest.raises(ProviderError) as exc:
                await p.complete(REQ)
            await p.aclose()
        assert exc.value.retryable and exc.value.status_code == 429 and exc.value.retry_after_s == 1.5
        assert "Rate limit reached" in exc.value.message and exc.value.kind == "rate_limit"

    async def test_client_errors_are_not_retryable(self) -> None:
        with fake_server() as (url, state):
            state.script.append(Scripted(status=400, body={"error": {"message": "bad model"}}))
            p = OpenAICompatibleProvider("m", {"base_url": url}, env())
            with pytest.raises(ProviderError) as exc:
                await p.complete(REQ)
            await p.aclose()
        assert not exc.value.retryable and "bad model" in exc.value.message

    async def test_stream_error_status_and_midstream_error(self) -> None:
        with fake_server() as (url, state):
            state.script.append(Scripted(status=503, body={"error": {"message": "overloaded"}}))
            state.script.append(
                Scripted(events=['data: {"choices":[{"delta":{"content":"par"}}]}', 'data: {"error":{"message":"stream broke"}}'])
            )
            p = OpenAICompatibleProvider("m", {"base_url": url, "stream": True}, env())
            with pytest.raises(ProviderError) as first:
                await p.complete(REQ)
            with pytest.raises(ProviderError) as second:
                await p.complete(REQ)
            await p.aclose()
        assert first.value.retryable and first.value.status_code == 503
        assert second.value.retryable and "stream broke" in second.value.message

    async def test_network_failure_is_retryable(self) -> None:
        p = OpenAICompatibleProvider("m", {"base_url": "http://127.0.0.1:1"}, env())
        with pytest.raises(ProviderError) as exc:
            await p.complete(REQ)
        await p.aclose()
        assert exc.value.retryable and exc.value.kind == "network"

    async def test_timeout_is_retryable(self) -> None:
        with fake_server() as (url, state):
            state.script.append(Scripted(body=openai_reply("slow"), delay_s=0.5))
            p = OpenAICompatibleProvider("m", {"base_url": url}, env(), client=httpx.AsyncClient(timeout=0.1))
            with pytest.raises(ProviderError) as exc:
                await p.complete(REQ)
            await p.aclose()
        assert exc.value.retryable and exc.value.kind == "timeout"

    async def test_api_key_env_indirection(self) -> None:
        with fake_server() as (url, state):
            state.script.append(Scripted(body=openai_reply("ok")))
            p = OpenAICompatibleProvider("m", {"base_url": url, "api_key_env": "OLLAMA_KEY"}, env(OLLAMA_KEY="ollama-secret"))
            await p.complete(REQ)
            await p.aclose()
        assert state.headers[0]["authorization"] == "Bearer ollama-secret"

    async def test_embeddings(self) -> None:
        with fake_server() as (url, state):
            state.script.append(Scripted(body={"data": [{"index": 1, "embedding": [0, 1]}, {"index": 0, "embedding": [1, 0]}]}))
            p = OpenAICompatibleProvider("m", {"base_url": url}, env())
            vectors = await p.embed(["a", "b"], "embed-model")
            await p.aclose()
        assert vectors == [[1.0, 0.0], [0.0, 1.0]] and state.paths == ["/embeddings"] and state.requests[0]["model"] == "embed-model"


class TestAnthropic:
    async def test_messages_request_shape_and_usage(self) -> None:
        with fake_server() as (url, state):
            state.script.append(Scripted(body=anthropic_reply("Hi there", 13, 5)))
            p = AnthropicProvider("claude-test", {"base_url": url}, env())
            r = await p.complete(REQ)
            await p.aclose()
        assert (r.text, r.prompt_tokens, r.completion_tokens, r.finish_reason) == ("Hi there", 13, 5, "end_turn")
        body, headers = state.requests[0], state.headers[0]
        assert state.paths == ["/v1/messages"]
        assert body["system"] == "Be brief." and body["messages"] == [{"role": "user", "content": "Say hi"}] and body["max_tokens"] == 50
        assert headers["x-api-key"] == "ak-test" and headers["anthropic-version"] == "2023-06-01"

    async def test_streaming_events(self) -> None:
        with fake_server() as (url, state):
            state.script.append(Scripted(events=anthropic_stream(["Hel", "lo"], 21, 6)))
            p = AnthropicProvider("claude-test", {"base_url": url, "stream": True}, env())
            r = await p.complete(REQ)
            await p.aclose()
        assert (r.text, r.prompt_tokens, r.completion_tokens, r.finish_reason) == ("Hello", 21, 6, "end_turn")
        assert state.requests[0]["stream"] is True

    async def test_overloaded_and_stream_error(self) -> None:
        with fake_server() as (url, state):
            state.script.append(
                Scripted(status=529, body={"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})
            )
            state.script.append(
                Scripted(events=["event: error", 'data: {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}'])
            )
            p = AnthropicProvider("c", {"base_url": url, "stream": True}, env())
            with pytest.raises(ProviderError) as first:
                await p.complete(REQ)
            with pytest.raises(ProviderError) as second:
                await p.complete(REQ)
            await p.aclose()
        assert first.value.retryable and first.value.kind == "overloaded" and "Overloaded" in first.value.message
        assert second.value.retryable and second.value.kind == "overloaded_error"

    async def test_default_max_tokens_and_temperature_cap(self) -> None:
        with fake_server() as (url, state):
            state.script.append(Scripted(body=anthropic_reply("x")))
            p = AnthropicProvider("c", {"base_url": url, "default_max_tokens": 77}, env())
            await p.complete(CompletionRequest(model="c", messages=[Message(role="user", content="u")], temperature=1.7))
            await p.aclose()
        assert state.requests[0]["max_tokens"] == 77 and state.requests[0]["temperature"] == 1.0 and "system" not in state.requests[0]


async def test_executor_retries_rate_limits_against_fake_servers() -> None:
    """End to end through the executor: 429 then 200 (OpenAI), 529 then 200 (Anthropic)."""
    with fake_server() as (oa_url, oa), fake_server() as (an_url, an):
        oa.script += [
            Scripted(status=429, body={"error": {"message": "slow down"}}, headers={"retry-after": "0"}),
            Scripted(body=openai_reply('{"ok": true}', 20, 4)),
        ]
        an.script += [
            Scripted(status=529, body={"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}),
            Scripted(body=anthropic_reply('{"ok": true}', 18, 4)),
        ]
        targets = [
            TargetSpec(name="openai/test", provider="openai", provider_model="gpt-4o-mini", config={"base_url": oa_url}),
            TargetSpec(name="anthropic/test", provider="anthropic", provider_model="claude-x", config={"base_url": an_url}),
        ]
        e = env()
        delays: list[float] = []

        async def fake_sleep(s: float) -> None:
            delays.append(s)

        executor = Executor(
            PromptSpec(user_template="Return JSON for {{x}}"),
            targets,
            RunPolicy(max_retries=2, retry_base_delay_ms=10),
            lambda t: build_provider(t, e),
            sleep=fake_sleep,
        )
        results = await executor.run([CaseSpec(key="k", name="k", variables={"x": 1}, assertions=[{"type": "json_valid"}])])
    assert [(r.model, r.status, r.attempts) for r in results] == [("openai/test", "passed", 2), ("anthropic/test", "passed", 2)]
    assert results[0].prompt_tokens == 20 and results[1].prompt_tokens == 18
    # Both targets retried once; the OpenAI 429 carried Retry-After: 0, the 529 used jittered backoff.
    assert len(delays) == 2 and 0.0 in delays and max(delays) > 0
    assert an.requests[1]["messages"] == [{"role": "user", "content": "Return JSON for 1"}]


def test_provider_status_never_leaks_secrets() -> None:
    status = provider_status(env(OPENAI_BASE_URL="http://localhost:11434/v1"))
    assert {s["provider"] for s in status} == {"local", "openai", "anthropic"}
    assert all(s["configured"] for s in status)
    assert "sk-test" not in json.dumps(status) and "ak-test" not in json.dumps(status)
    bare = provider_status(ProviderEnv.from_env({}))
    assert [s["configured"] for s in bare] == [True, False, False]
