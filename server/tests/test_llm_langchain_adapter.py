"""LangChain over Bifrost (ADR 0047, #1122): the adapter and the example graph, on fakes."""

import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from pydantic import AnyHttpUrl
from sbam_workers.llm.client import ALIASES, UnknownAlias
from sbam_workers.llm.langchain_adapter import BifrostChatModel
from sbam_workers.llm.langgraph_example import run_draft_critique
from sbam_workers.settings import WorkerSettings

BIFROST = "http://bifrost-test:8080"


def _settings() -> WorkerSettings:
    return WorkerSettings(  # type: ignore[call-arg]
        _env_file=None,
        temporal_host="temporal:7233",
        database_url="sqlite://",
        bifrost_url=AnyHttpUrl(BIFROST),
    )


def _completion(text: str, model: str = "openai/gpt-4o") -> dict[str, Any]:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 1,
        "model": model,
        "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}
        ],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
    }


class Wire:
    """A fake Bifrost: records every request and answers from a script (or a fixed reply)."""

    def __init__(self, replies: list[str] | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.replies = list(replies or ["pong"])

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        text = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return httpx.Response(200, json=_completion(text))

    def model(self, alias: str = "sbam-sow", **kw: Any) -> BifrostChatModel:
        transport = httpx.MockTransport(self.handler)
        return BifrostChatModel(
            alias,
            settings=_settings(),
            http_client=httpx.Client(transport=transport),
            http_async_client=httpx.AsyncClient(transport=transport),
            **kw,
        )

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests]


def test_llm_adapter_t01_posts_the_alias_to_bifrost() -> None:
    wire = Wire()
    out = wire.model("sbam-codegen").invoke("ping")
    assert out.content == "pong"
    (request,) = wire.requests
    assert request.method == "POST"
    assert str(request.url) == f"{BIFROST}/v1/chat/completions"
    assert wire.bodies()[0]["model"] == "sbam-codegen"


def test_llm_adapter_t01b_async_path_posts_the_alias_too() -> None:
    async def scenario() -> None:
        wire = Wire()
        out = await wire.model("sbam-testgen").ainvoke("ping")
        assert out.content == "pong"
        assert str(wire.requests[0].url) == f"{BIFROST}/v1/chat/completions"
        assert wire.bodies()[0]["model"] == "sbam-testgen"

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "name", ["gpt-4o", "openai/gpt-4o", "anthropic/claude-haiku-5.5", "sbam-embed", "sbam-", ""]
)
def test_llm_adapter_t02_unknown_alias_is_rejected_before_any_http(name: str) -> None:
    wire = Wire()
    with pytest.raises(UnknownAlias):
        wire.model(name)
    assert wire.requests == []


def test_llm_adapter_t02b_renaming_the_model_later_is_still_rejected() -> None:
    wire = Wire()
    model = wire.model("sbam-sow")
    model.model_name = "openai/gpt-4o"
    with pytest.raises(UnknownAlias):
        model.invoke("ping")
    with pytest.raises(UnknownAlias):
        wire.model("sbam-sow").invoke("ping", model="gpt-4o")
    assert wire.requests == []


def test_llm_adapter_t02c_every_known_alias_is_accepted() -> None:
    for alias in ALIASES:
        assert Wire().model(alias).alias == alias


def test_llm_adapter_t03_never_emits_a_provider_name_or_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Even with provider settings in the environment, the traffic goes to Bifrost, by alias.
    monkeypatch.setenv("OPENAI_API_BASE", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-looking-secret")
    wire = Wire()
    model = wire.model("sbam-sow", temperature=0.2, max_tokens=50)
    model.invoke("ping")
    model.bind(stop=["x"]).invoke("again")
    assert len(wire.requests) == 2
    for request, body in zip(wire.requests, wire.bodies(), strict=True):
        assert request.url.host == "bifrost-test"
        assert str(request.url).startswith(BIFROST)
        assert body["model"] in ALIASES
        assert "/" not in body["model"]  # no "openai/gpt-4o" style provider/model id
        assert "provider" not in body
        assert "sk-real-looking-secret" not in request.headers.get("authorization", "")
        blob = request.content.decode() + str(request.url) + str(dict(request.headers))
        for needle in ("api.openai.com", "anthropic", "googleapis", "openrouter", "nvidia"):
            assert needle not in blob


def test_llm_adapter_t03b_there_is_no_way_to_pass_a_base_url_or_key() -> None:
    with pytest.raises(TypeError):
        BifrostChatModel("sbam-sow", base_url="https://api.openai.com/v1")  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        BifrostChatModel("sbam-sow", api_key="sk-x")  # type: ignore[call-arg]


class _Scripted(FakeListChatModel):
    """Answers from a script and counts the calls (the fake's own index wraps around after the last
    reply)."""

    calls: int = 0

    def _call(self, *args: Any, **kwargs: Any) -> str:
        self.calls += 1
        return super()._call(*args, **kwargs)


def _scripted(*replies: str) -> tuple[_Scripted, Callable[[], int]]:
    model = _Scripted(responses=list(replies))
    return model, lambda: model.calls


def test_llm_graph_t04_approved_first_time_takes_two_calls() -> None:
    async def scenario() -> None:
        model, calls = _scripted("first draft", "OK")
        result = await run_draft_critique("Say hi", model=model)
        assert result["draft"] == "first draft"
        assert result["revisions"] == 0
        assert calls() == 2

    asyncio.run(scenario())


def test_llm_graph_t04b_one_revision_then_stops_even_if_never_approved() -> None:
    async def scenario() -> None:
        model, calls = _scripted(
            "draft one", "REVISE: shorter", "draft two", "REVISE: still no", "never used"
        )
        result = await run_draft_critique("Say hi", model=model, max_revisions=1)
        assert result["draft"] == "draft two"
        assert result["critique"] == "REVISE: still no"
        assert result["revisions"] == 1
        assert calls() == 4  # draft, critique, revise, critique: the loop is bounded

    asyncio.run(scenario())


def test_llm_graph_t04c_revision_is_approved_on_the_second_pass() -> None:
    async def scenario() -> None:
        model, calls = _scripted("draft one", "REVISE: shorter", "draft two", "OK")
        result = await run_draft_critique("Say hi", model=model)
        assert (result["draft"], result["revisions"], calls()) == ("draft two", 1, 4)

    asyncio.run(scenario())


def test_llm_graph_t04d_no_loop_when_max_revisions_is_zero() -> None:
    async def scenario() -> None:
        model, calls = _scripted("draft one", "REVISE: x", "unused", "unused")
        result = await run_draft_critique("Say hi", model=model, max_revisions=0)
        assert (result["draft"], calls()) == ("draft one", 2)

    asyncio.run(scenario())


def test_llm_graph_t04e_the_graph_over_the_adapter_calls_bifrost_by_alias() -> None:
    async def scenario() -> None:
        wire = Wire(["draft one", "REVISE: shorter", "draft two", "OK"])
        result = await run_draft_critique("Say hi", model=wire.model("sbam-sow"))
        assert result["draft"] == "draft two"
        assert [b["model"] for b in wire.bodies()] == ["sbam-sow"] * 4
        assert {r.url.host for r in wire.requests} == {"bifrost-test"}

    asyncio.run(scenario())
