"""LangChain over Bifrost (ADR 0047, #1122): `BifrostChatModel`.

A LangChain chat model for LangGraph nodes that need free-form or looping model calls. It is the
same single chokepoint `LlmClient` uses, not a second way out:

- It talks to `settings.bifrost_url` and nothing else. There is no parameter for a base URL, a
  provider or an API key, so none can be passed.
- It names an `sbam-*` alias, never a provider or a model. Anything else is `UnknownAlias` (the
  same error `LlmClient.run` raises), before any HTTP. The request payload is checked again where
  it is built, so renaming the model after construction, or passing `model=` per call, cannot get
  around it.
- Which provider and model sit behind an alias is Bifrost's routing config (`compose/bifrost`), so
  a provider swap is a config edit and this file never changes
  (docs/runbooks/swapping-llm-provider.md).

It is built on `langchain-openai`'s client because Bifrost speaks the OpenAI wire format; that is
a transport detail, not an OpenAI dependency. Bifrost does not enforce auth on inference (the
network is internal), so the API key is a fixed placeholder, never a real secret.

Not here yet, on purpose: `LlmClient`'s governance (budgets, derivative cache, `llm_calls` rows,
Langfuse trace, schema re-ask). Until that parity lands, use this for graph control flow only and
keep structured, billed calls on `LlmClient.run` (ADR 0047, decision 4).
"""

from typing import Any

import httpx
from langchain_core.language_models import LanguageModelInput
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from sbam_workers.llm.client import ALIASES, UnknownAlias
from sbam_workers.settings import WorkerSettings

# Bifrost ignores the key (enforce_auth_on_inference is false); the OpenAI client insists on one.
_PLACEHOLDER_KEY = "sbam-bifrost-no-key"


def _check_alias(alias: str) -> None:
    if alias not in ALIASES:
        raise UnknownAlias(f"{alias!r} is not an sbam alias; use one of {', '.join(ALIASES)}")


class BifrostChatModel(ChatOpenAI):
    """A LangChain chat model that sends `model=<sbam-* alias>` to Bifrost (OpenAI-compatible)."""

    def __init__(
        self,
        alias: str,
        *,
        settings: WorkerSettings,
        temperature: float | None = None,
        max_tokens: int | None = None,
        max_retries: int = 0,
        http_client: httpx.Client | None = None,
        http_async_client: httpx.AsyncClient | None = None,
    ) -> None:
        # `max_retries` defaults to 0: Bifrost already retries and falls back, and Temporal retries
        # the activity, so a third layer would multiply the attempts.
        _check_alias(alias)
        super().__init__(
            model=alias,
            base_url=f"{str(settings.bifrost_url).rstrip('/')}/v1",
            api_key=SecretStr(_PLACEHOLDER_KEY),
            temperature=temperature,
            max_completion_tokens=max_tokens,
            timeout=settings.llm_timeout_seconds,
            max_retries=max_retries,
            use_responses_api=False,  # Bifrost's contract here is /v1/chat/completions
            http_client=http_client,
            http_async_client=http_async_client,
        )

    @property
    def alias(self) -> str:
        return self.model_name

    @property
    def _llm_type(self) -> str:
        return "sbam-bifrost-chat"

    def _get_request_payload(
        self,
        input_: LanguageModelInput,
        *,
        stop: list[str] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        _check_alias(str(payload.get("model")))
        return payload
