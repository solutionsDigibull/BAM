#!/usr/bin/env python3
"""Cognee gateway, local only: lets worker-knowledge (Cognee) use the Claude Code CLI for its chat calls.

Cognee talks to one OpenAI-style gateway for its LLM and its embeddings (`LLM_ENDPOINT`, `EMBEDDING_ENDPOINT`;
its preflight insists on a single gateway host). This service is that host:

  POST /v1/chat/completions   -> the agent-runner sidecar's `/v1/ask` (the Claude Code CLI, every tool off)
  anything else under /v1/    -> forwarded unchanged to Bifrost (the embeddings keep their existing route)
  GET  /healthz               -> 200

Chat calls need `Authorization: Bearer <AGENT_RUNNER_SECRET>`; the Claude seat token never reaches this container.
Cognee's structured output runs in instructor's JSON mode: the schema is in the system message and the reply is
the message content, so a plain text answer is enough. Tool calls and images are refused (400).
It is an exception to "LLM calls go only through Bifrost" for local development, like the sidecar itself.
"""

from __future__ import annotations

import hmac
import itertools
import json
import os
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

SECRET = os.environ.get("AGENT_RUNNER_SECRET", "")
SIDECAR = os.environ.get("AGENT_RUNNER_URL", "http://agent-runner:8099").rstrip("/")
UPSTREAM = os.environ.get("COGNEE_GATEWAY_UPSTREAM", "http://bifrost:8080").rstrip("/")
ASK_TIMEOUT_S = int(os.environ.get("COGNEE_GATEWAY_ASK_TIMEOUT_S", "3600"))  # the sidecar serialises asks: a call can queue
PORT = int(os.environ.get("COGNEE_GATEWAY_PORT", "8100"))
ROLES = ("system", "user", "assistant")
COUNTER = itertools.count(1)


def log(message: str) -> None:
    print(f"[cognee-gateway] {message}", file=sys.stderr, flush=True)


class Refused(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def text_of(content: Any) -> str:
    """A message's text: a string, or a list of text parts. An image part is refused."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text", "")))
            else:
                raise Refused(400, "only text content is supported (no images or audio)")
        return "\n".join(parts)
    raise Refused(400, "unreadable message content")


def strip_fences(text: str) -> str:
    """The reply with a surrounding ```json fence removed (the CLI likes to add one)."""
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.split("\n")
        lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return stripped


def wants_json(body: dict[str, Any]) -> tuple[bool, str]:
    """(JSON expected, extra instruction) from the request's response_format."""
    fmt = body.get("response_format")
    if not isinstance(fmt, dict):
        return False, ""
    kind = fmt.get("type")
    if kind == "json_schema":
        schema = (fmt.get("json_schema") or {}).get("schema")
        hint = "Reply with a single JSON object only, no markdown fences, no commentary."
        if schema:
            hint += " It must match this JSON schema: " + json.dumps(schema)
        return True, hint
    if kind == "json_object":
        return True, "Reply with a single JSON object only, no markdown fences, no commentary."
    return False, ""


def ask_cli(messages: list[dict[str, str]]) -> dict[str, Any]:
    payload = json.dumps({"job_id": f"cognee:{next(COUNTER)}", "messages": messages}).encode()
    request = urllib.request.Request(
        f"{SIDECAR}/v1/ask", data=payload, headers={"Content-Type": "application/json", "X-Agent-Token": SECRET}
    )
    try:
        with urllib.request.urlopen(request, timeout=ASK_TIMEOUT_S) as response:  # noqa: S310 - internal URL
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raise Refused(502 if exc.code >= 500 else exc.code, f"the CLI sidecar answered {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise Refused(502, f"the CLI sidecar is not reachable ({type(exc).__name__})") from exc


def complete(body: dict[str, Any]) -> dict[str, Any]:
    if body.get("tools") or body.get("functions") or body.get("tool_choice"):
        raise Refused(400, "tool calls are not supported by this gateway (use JSON mode)")
    raw = body.get("messages")
    if not isinstance(raw, list) or not raw:
        raise Refused(400, "messages are required")
    json_expected, hint = wants_json(body)
    messages: list[dict[str, str]] = []
    for item in raw:
        role = item.get("role") if isinstance(item, dict) else None
        if role not in ROLES:
            raise Refused(400, f"unsupported message role {role!r}")
        messages.append({"role": role, "content": text_of(item.get("content"))})
    if hint:
        if messages[0]["role"] == "system":
            messages[0] = {"role": "system", "content": messages[0]["content"] + "\n\n" + hint}
        else:
            messages.insert(0, {"role": "system", "content": hint})
    result = ask_cli(messages)
    if result.get("status") != "ok" or not isinstance(result.get("text"), str):
        raise Refused(502, str(result.get("reason") or "the CLI sidecar failed")[:240])
    text = strip_fences(result["text"]) if json_expected else result["text"]
    tokens_in, tokens_out = int(result.get("tokens_in") or 0), int(result.get("tokens_out") or 0)
    return {
        "id": f"chatcmpl-cli-{int(time.time() * 1000)}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": str(body.get("model") or "claude-cli"),
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": tokens_in, "completion_tokens": tokens_out, "total_tokens": tokens_in + tokens_out},
    }


def as_stream(completion: dict[str, Any]) -> bytes:
    """The same answer as one server-sent-events chunk (for a caller that asked for stream=true)."""
    choice = completion["choices"][0]
    first = {
        "id": completion["id"], "object": "chat.completion.chunk", "created": completion["created"],
        "model": completion["model"],
        "choices": [{"index": 0, "delta": {"role": "assistant", "content": choice["message"]["content"]}, "finish_reason": None}],
    }  # fmt: skip
    last = {
        "id": completion["id"], "object": "chat.completion.chunk", "created": completion["created"],
        "model": completion["model"], "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        "usage": completion["usage"],
    }  # fmt: skip
    return f"data: {json.dumps(first)}\n\ndata: {json.dumps(last)}\n\ndata: [DONE]\n\n".encode()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the base class name
        return

    def _send(self, code: int, raw: bytes, content_type: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _error(self, code: int, message: str) -> None:
        kind = "invalid_request_error" if code < 500 else "api_error"
        self._send(code, json.dumps({"error": {"message": message, "type": kind}}).encode())

    def _body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))

    def _proxy(self) -> None:
        """Everything that is not a chat call goes to Bifrost as it came (the embeddings)."""
        data = self._body() if self.command == "POST" else None
        headers = {k: v for k, v in self.headers.items() if k.lower() in ("authorization", "content-type", "accept")}
        request = urllib.request.Request(f"{UPSTREAM}{self.path}", data=data, headers=headers, method=self.command)
        try:
            with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310 - internal URL
                self._send(response.status, response.read(), response.headers.get("Content-Type", "application/json"))
        except urllib.error.HTTPError as exc:
            self._send(exc.code, exc.read(), exc.headers.get("Content-Type", "application/json"))
        except (urllib.error.URLError, TimeoutError):
            self._error(502, "the upstream gateway is not reachable")

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/healthz":
            return self._send(200, b"{}")
        if self.path.startswith("/v1/"):
            return self._proxy()
        self._error(404, "not found")

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        if path != "/v1/chat/completions":
            if path.startswith("/v1/"):
                return self._proxy()
            self._body()
            return self._error(404, "not found")
        auth = self.headers.get("Authorization", "")
        if not hmac.compare_digest(auth, f"Bearer {SECRET}"):
            self._body()
            return self._error(401, "bad key")
        try:
            body = json.loads(self._body() or b"{}")
            if not isinstance(body, dict):
                raise Refused(400, "the body must be a JSON object")
            completion = complete(body)
        except ValueError:
            return self._error(400, "the body is not valid JSON")
        except Refused as exc:
            log(f"refused {exc.code}: {exc}")
            return self._error(exc.code, str(exc))
        if body.get("stream"):
            return self._send(200, as_stream(completion), "text/event-stream")
        self._send(200, json.dumps(completion).encode())


def main() -> None:
    if not SECRET:
        sys.exit("AGENT_RUNNER_SECRET is not set: refusing to start")
    log(f"listening on :{PORT}; chat -> {SIDECAR}, everything else -> {UPSTREAM}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()  # noqa: S104 - internal network only


if __name__ == "__main__":
    main()
