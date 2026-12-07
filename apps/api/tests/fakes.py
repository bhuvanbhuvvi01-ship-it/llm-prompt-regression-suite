"""Fake OpenAI and Anthropic HTTP servers (real sockets, real HTTP, real SSE) for adapter tests.

Each server records requests and serves a scripted queue of responses so tests can exercise
success, usage accounting, streaming, rate limits with Retry-After, 5xx and client errors.
"""

import json
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass
class Scripted:
    status: int = 200
    body: Any = None
    headers: dict[str, str] = field(default_factory=dict)
    # For streaming responses: the SSE lines (without trailing blank lines) to send.
    events: list[str] | None = None
    delay_s: float = 0.0


@dataclass
class FakeState:
    script: list[Scripted] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)
    headers: list[dict[str, str]] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)


def free_port(start: int = 4550, end: int = 4599) -> int:
    for port in range(start, end + 1):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("no free port in 4550-4599")


def openai_reply(text: str, prompt_tokens: int = 11, completion_tokens: int = 7, finish: str = "stop") -> dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": "fake-model",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": finish}],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def openai_stream(pieces: list[str], prompt_tokens: int = 9, completion_tokens: int = 4) -> list[str]:
    lines = [f"data: {json.dumps({'choices': [{'index': 0, 'delta': {'role': 'assistant'}}]})}"]
    lines += [f"data: {json.dumps({'choices': [{'index': 0, 'delta': {'content': p}}]})}" for p in pieces]
    lines.append(f"data: {json.dumps({'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]})}")
    lines.append(f"data: {json.dumps({'choices': [], 'usage': {'prompt_tokens': prompt_tokens, 'completion_tokens': completion_tokens}})}")
    lines.append("data: [DONE]")
    return lines


def anthropic_reply(text: str, input_tokens: int = 13, output_tokens: int = 5) -> dict[str, Any]:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-test",
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
    }


def anthropic_stream(pieces: list[str], input_tokens: int = 21, output_tokens: int = 6) -> list[str]:
    events: list[tuple[str, dict[str, Any]]] = [
        (
            "message_start",
            {"type": "message_start", "message": {"id": "msg_1", "usage": {"input_tokens": input_tokens, "output_tokens": 1}}},
        ),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        ("ping", {"type": "ping"}),
    ]
    events += [
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": p}}) for p in pieces
    ]
    events += [
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": output_tokens}}),
        ("message_stop", {"type": "message_stop"}),
    ]
    lines: list[str] = []
    for name, data in events:
        lines += [f"event: {name}", f"data: {json.dumps(data)}", ""]
    return lines


def _handler(state: FakeState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("content-length", "0"))
            raw = self.rfile.read(length)
            state.requests.append(json.loads(raw or b"{}"))
            state.headers.append({k.lower(): v for k, v in self.headers.items()})
            state.paths.append(self.path)
            item = state.script.pop(0) if state.script else Scripted(status=500, body={"error": {"message": "script exhausted"}})
            if item.delay_s:
                import time

                time.sleep(item.delay_s)
            if item.events is not None and item.status == 200:
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("cache-control", "no-cache")
                self.send_header("connection", "close")
                self.end_headers()
                for line in item.events:
                    self.wfile.write((line + "\n").encode())
                    if line.startswith("data:"):
                        self.wfile.write(b"\n")
                    self.wfile.flush()
                self.close_connection = True
                return
            payload = json.dumps(item.body if item.body is not None else {}).encode()
            self.send_response(item.status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(payload)))
            for k, v in item.headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(payload)

    return Handler


@contextmanager
def fake_server() -> Iterator[tuple[str, FakeState]]:
    state = FakeState()
    port = free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), _handler(state))
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", state
    finally:
        server.shutdown()
        server.server_close()
