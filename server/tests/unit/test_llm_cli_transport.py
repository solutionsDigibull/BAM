"""CLI transport: an alias named in `LLM_CLI_ALIASES` is answered by the Claude Code CLI sidecar.

The sidecar's `/v1/ask` is faked with httpx's mock transport; `LlmClient._post_cli` must return the
same `Reply` Bifrost would, and every failure must map to the error class the wrapper retries
or not.
"""

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import httpx
from sbam_workers.llm.client import (
    CLI_MODEL_PREFIX,
    LlmClient,
    LlmRequestRejected,
    LlmTransportError,
    cli_aliases,
    is_fallback,
)
from sbam_workers.llm.store import LlmScope

SCOPE = LlmScope(
    tenant_id=uuid.uuid4(),
    project_id=uuid.uuid4(),
    correlation_id="c",
    temporal_workflow_id="build-x-1",
    activity_id="review_code:x:1:7:0",
)
MESSAGES: list[Any] = [
    {"role": "system", "content": "judge"},
    {"role": "user", "content": "spec and diff"},
]


def make_client() -> LlmClient:
    client = LlmClient.__new__(LlmClient)
    client.settings = SimpleNamespace(llm_cli_aliases="sbam-reviewer", llm_timeout_seconds=5.0)  # type: ignore[assignment]
    client.http = None  # no injected client: the shared one (built from the patched httpx)
    return client


def run_with(handler: Any, monkeypatch_env: bool = True) -> Any:
    """`_post_cli` against a fake sidecar (the real httpx.AsyncClient, a mock transport)."""
    import os

    seen = {
        "url": os.environ.get("AGENT_RUNNER_URL"),
        "secret": os.environ.get("AGENT_RUNNER_SECRET"),
    }
    if monkeypatch_env:
        os.environ["AGENT_RUNNER_URL"] = "http://sidecar:8099"
        os.environ["AGENT_RUNNER_SECRET"] = "s3cret"  # noqa: S105 - a test value
    real = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    # the client module uses this same httpx module object, so patching it here reaches `_post_cli`
    setattr(httpx, "AsyncClient", lambda *a, **k: real(*a, transport=transport, **k))  # noqa: B010
    try:
        return asyncio.run(make_client()._post_cli("sbam-reviewer", MESSAGES, SCOPE))
    finally:
        setattr(httpx, "AsyncClient", real)  # noqa: B010
        for key, name in (("url", "AGENT_RUNNER_URL"), ("secret", "AGENT_RUNNER_SECRET")):
            if seen[key] is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = str(seen[key])


def test_cli_t01_aliases_are_parsed_from_the_setting() -> None:
    assert cli_aliases("sbam-reviewer, sbam-testgen ,") == {"sbam-reviewer", "sbam-testgen"}
    assert cli_aliases("") == frozenset()


def test_cli_t02_a_good_answer_becomes_a_reply() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["token"] = request.headers.get("X-Agent-Token")
        captured["path"] = request.url.path
        captured["body"] = request.content.decode()
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "text": '{"verdict": "PASS", "findings": []}',
                "model": "claude-sonnet-5-5",
                "tokens_in": 1200,
                "tokens_out": 20,
                "cost_usd": 0.05,
            },
        )

    reply = run_with(handler)
    assert reply.text.startswith('{"verdict"')
    assert reply.model == f"{CLI_MODEL_PREFIX}claude-sonnet-5-5"
    assert (reply.tokens_in, reply.tokens_out, reply.cost_usd) == (1200, 20, 0.05)
    assert captured["path"] == "/v1/ask"
    assert captured["token"] == "s3cret"  # noqa: S105 - a test value
    assert '"role":"system"' in captured["body"] and "spec and diff" in captured["body"]


def test_cli_t03_a_cli_reply_is_never_called_a_fallback() -> None:
    assert is_fallback("sbam-reviewer", f"{CLI_MODEL_PREFIX}claude-sonnet-5-5") is False
    assert is_fallback("sbam-reviewer", "openai/gpt-4o") is True  # unchanged


def test_cli_t04_failures_map_to_retryable_or_refused() -> None:
    def failed(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "failed", "reason": "the CLI timed out"})

    def down(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    def bad_token(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"status": "failed", "reason": "bad token"})

    def garbage(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "ok", "model": "m"})  # no text

    for handler, expected in (
        (failed, LlmTransportError),
        (down, LlmTransportError),
        (garbage, LlmTransportError),
        (bad_token, LlmRequestRejected),
    ):
        try:
            run_with(handler)
        except expected:
            continue
        raise AssertionError(f"{handler.__name__} did not raise {expected.__name__}")


def test_cli_t05_without_the_sidecar_address_the_call_is_refused() -> None:
    import os

    saved = {k: os.environ.pop(k, None) for k in ("AGENT_RUNNER_URL", "AGENT_RUNNER_SECRET")}
    try:
        try:
            asyncio.run(make_client()._post_cli("sbam-reviewer", MESSAGES, SCOPE))
        except LlmRequestRejected:
            return
        raise AssertionError("expected LlmRequestRejected")
    finally:
        for key, value in saved.items():
            if value is not None:
                os.environ[key] = value
