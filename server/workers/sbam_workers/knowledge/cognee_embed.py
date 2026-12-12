"""Cognee's embeddings through the tenant vector cache, metered (#1124, ADR 0046 decision 10).

Cognee embeds with its own engine (`OpenAICompatibleEmbeddingEngine`, the openai SDK straight to
Bifrost), so its embedding calls passed neither `llm/embed.py`'s cache nor the #420 LiteLLM
callback: no `llm_calls` row, invisible to the budgets. `install_embedding_cache` replaces the
`embed_text` of Cognee's engine singleton (every consumer, `EmbeddingGateway` included, calls the
engine's `embed_text`) with `embed_cached` under the running metered block's tenant and project:
a cached text makes no call, a miss is one budget-checked call that writes one `sbam-embed` row.
The rest of the engine (tokenizer, model, batch size, input limit) is Cognee's own.

Hits in practice: Cognee chunks the whole `doc.md` with its own chunker and relevance embeds
`okf.build_chunks` blocks, so the two rarely share a text. Hits come from Cognee's own repeats: a
rebuild or retry, the same document in another project of the tenant, repeated search queries.
Cognee's vectors are stored with no document version (its chunks are no one version's text), so
the per-version purge does not remove them; like a goal's vector, they stay until the tenant goes.

A reached budget ends the build the way the chat calls' cap does (`CogneeStopped(TOKEN_CAP)`), and
Bifrost's no-credit answer the way #777 does (`CREDIT_EXHAUSTED`). A call outside a metered block
(nothing in SBAM makes one) goes to Cognee's own engine, unrecorded, as before.
"""

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from sbam_workers.llm import meter
from sbam_workers.llm.budget import Budget, BudgetExceeded
from sbam_workers.llm.client import LlmTransportError
from sbam_workers.llm.embed import EMBED_DIMS, EmbedMeter, SqlVectorCache, embed_cached
from sbam_workers.llm.store import CallStore
from sbam_workers.llm.trace import LangfuseTracer
from sbam_workers.settings import WorkerSettings

log = logging.getLogger("sbam_workers.knowledge.cognee_embed")
MARK = "_sbam_embedding_cache"


@dataclass(frozen=True)
class _Deps:
    store: CallStore
    budget: Budget
    settings: WorkerSettings
    sessions: sessionmaker[Session]
    tracer: LangfuseTracer | None


_deps: _Deps | None = None


def configure(
    store: CallStore,
    budget: Budget,
    settings: WorkerSettings,
    sessions: sessionmaker[Session],
    tracer: LangfuseTracer | None = None,
) -> None:
    """What the cached engine records with: the store and budget `meter.install` uses."""
    global _deps
    _deps = _Deps(store, budget, settings, sessions, tracer)


def install_embedding_cache(engine: Any = None) -> bool:
    """Route `engine` (default: Cognee's singleton) through the cache, once. False when it is not
    installed: not configured, or the engine's size is not the cache's pinned one."""
    if _deps is None:
        return False
    if engine is None:
        from cognee.infrastructure.databases.vector.embeddings.get_embedding_engine import (
            get_embedding_engine,
        )

        engine = get_embedding_engine()
    if getattr(engine, MARK, False):
        return True
    if engine.get_vector_size() != EMBED_DIMS:
        log.error(
            "Cognee's embedding size %s is not the cache's %s; its embeddings are not cached",
            engine.get_vector_size(),
            EMBED_DIMS,
        )
        return False
    engine.embed_text = _cached(engine.embed_text, _deps)
    setattr(engine, MARK, True)
    return True


def _cached(original: Any, deps: _Deps) -> Any:
    from cognee.infrastructure.databases.vector.embeddings.EmbeddingEngine import EmbeddingResult

    warned = False

    async def embed_text(text: list[str]) -> Any:
        nonlocal warned
        scope, stop = meter.current()
        if scope is None:
            if not warned:
                log.warning("a Cognee embedding outside a metered block; not cached or recorded")
                warned = True
            return await original(text)
        tokens: list[int] = []
        meter_ = EmbedMeter(deps.store, deps.budget, scope, deps.tracer, tokens.append)
        cache = SqlVectorCache(deps.sessions, scope.tenant_id, scope.project_id)
        try:
            vectors = await embed_cached(deps.settings, text, cache, meter=meter_)
        except BudgetExceeded as exc:
            raise _stopped(stop, meter.StopCause.TOKEN_CAP, str(exc)) from None
        except LlmTransportError as exc:
            if meter.credit_refused(str(exc)):
                raise _stopped(stop, meter.StopCause.CREDIT_EXHAUSTED, str(exc)) from None
            raise
        return EmbeddingResult(vectors, tokens=sum(tokens))

    return embed_text


def _stopped(stop: meter.Stop | None, cause: meter.StopCause, detail: str) -> meter.CogneeStopped:
    """End the running build (Cognee may swallow the exception; the flag still ends it)."""
    if stop is not None:
        stop.trigger(cause, detail)
    return meter.CogneeStopped(cause, detail)
