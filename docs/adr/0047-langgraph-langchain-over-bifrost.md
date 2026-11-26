# ADR 0047 — LangGraph + LangChain layered over the Bifrost gateway

- Status: Accepted
- Deciders: BRAIN session; repo owner (manishp-wk). User-directed, 2026-11-26.
- Related: #1122, `docs/runbooks/swapping-llm-provider.md`, golden rule "LLM calls go only through the Bifrost client with an alias; no direct SDK calls"

## Context

- The user wants LangChain/LangGraph to provide **provider-agnostic LLM swapping ("any provider, not specific")** and multi-step agent control.
- **Verified in code (not assumed):** provider swap already exists and is config-driven.
  - Workers call `LlmClient.run(alias, …)` → POST `{"model": "sbam-*"}` to Bifrost's OpenAI-compatible
    `/v1/chat/completions` (`server/workers/sbam_workers/llm/client.py`).
  - `compose/bifrost/config.bifrost.json` maps each `sbam-*` alias → provider+model (+fallbacks).
    Swapping a provider = editing that config; Bifrost natively fronts openai/anthropic/google/
    vertex/azure/bedrock/mistral/ollama/openrouter. Today only `openrouter` is wired.
- Golden rule: every model call goes through Bifrost (no direct provider SDKs). Governance —
  budgets (#419), derivative/replay cache, Langfuse `llm_calls` rows, bounded reask — lives in `LlmClient`.
- There is **no agent-loop framework today** (orchestration is Temporal). LangGraph adds that.

## Decision

1. **LangChain/LangGraph sit *over* Bifrost, never beside it.** Model traffic always reaches a provider
   through Bifrost by **alias**. No `ChatAnthropic`/`ChatVertexAI`/etc. provider SDKs.
2. **`BifrostChatModel`** — a LangChain `BaseChatModel` (thin wrapper over `langchain-openai`'s
   OpenAI-compatible client, or a custom adapter) configured with `base_url = settings.bifrost_url`
   and `model = <sbam-* alias>`. This gives the full LangChain/LangGraph surface while keeping the
   single Bifrost chokepoint.
3. **Provider swap stays a Bifrost config change** (`config.bifrost.json`), not code. "Any provider,
   not specific" is satisfied by Bifrost, which LangChain simply points at.
   Recipes for OpenAI, Claude, Gemini and NVIDIA NIM: `docs/runbooks/swapping-llm-provider.md`.
4. **Governance preserved:** structured/governed calls continue through `LlmClient.run()` (budgets,
   dedup, trace, reask). `BifrostChatModel` is for LangGraph nodes that need free-form/loop control;
   it still carries the alias, so Bifrost metering/routing apply. Budget/trace parity for adapter
   calls is tracked as a follow-up before any production use.
5. **LangGraph runs only inside Temporal activities** (never in deterministic workflow code).
6. **CI/tests use the mock provider.** No real provider calls in unit/CI.

## Consequences

- New deps: `langchain-core`, `langgraph`, `langchain-openai` (D1 review — `pyproject.toml`/lockfile).
- For *pure provider swap* LangChain is redundant with Bifrost; its value here is LangGraph orchestration.
- Rule-compliant: the golden rule and provider-agnostic swap both hold.

## Rejected

- **LangChain owning provider calls** (ChatAnthropic/etc. direct): violates "no direct SDK calls",
  bypasses budgets/dedup/trace/reask. Not done.
