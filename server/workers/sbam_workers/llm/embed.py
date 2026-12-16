"""Embeddings through Bifrost's `sbam-embed` alias (E6.2: ranking chunks when a bundle is too big).

The same route Cognee uses (#259), so the mock provider answers it in CI with deterministic
vectors. Vectors are only used to order chunks inside one activity, never stored, and the texts
are already the project's own bundle. Failures are `LlmTransportError` (retryable), like the chat
route's.

Metering (#1124): inside `metered(EmbedMeter(...))`, which every activity that embeds opens, each
Bifrost call is first checked against the budgets (`BudgetExceeded`: no call is made) and then
writes one `llm_calls` row (alias `sbam-embed`, tokens, cost; FAILED with the reason when it
failed), so the budgets count embedding spend. The row holds counts only, never text. Cache hits
make no call and no row. Outside a metered block (tests, scripts) nothing is recorded.

The embedding model refuses an input over 8,192 tokens (HTTP 400, every retry the same), so each
text is cut to MAX_INPUT_CHARS first. The vector only ranks the chunk; the full text still goes to
the prompt.

`embed_cached` (#1016, ADR 0046) keeps each vector in the tenant's `embedding_cache`: a text
already embedded with the pinned model (`EMBED_MODEL`, `EMBED_DIMS`) makes no call. A vector
answered by another model is used but never stored, so models never mix in the cache.
"""

import asyncio
import hashlib
import struct
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Protocol

import httpx
from sbam_api.db.repository import TenantContext
from sbam_api.llm.repository import EmbeddingCacheRepository
from sqlalchemy.orm import sessionmaker

from sbam_workers.llm.budget import Budget
from sbam_workers.llm.client import LlmClient, LlmTransportError, _cost
from sbam_workers.llm.http import shared_client
from sbam_workers.llm.meter import CREDIT_MARKER, credit_refused, record_call
from sbam_workers.llm.store import CallStore, LlmScope
from sbam_workers.llm.trace import LangfuseTracer
from sbam_workers.settings import WorkerSettings

EMBED_ALIAS = "sbam-embed"
BATCH = 64
# Well under 8,192 tokens even for dense text (numbers, part codes, non-Latin scripts: about one
# token per character at worst), and still the first several table rows or paragraphs of a chunk.
MAX_INPUT_CHARS = 6_000
# ADR 0046: the model `sbam-embed` routes to, and its size. The cache key holds both; relevance
# cut-offs are calibrated for this model only.
EMBED_MODEL: Final = "text-embedding-3-small"
EMBED_DIMS: Final = 1536


@dataclass(frozen=True)
class EmbedMeter:
    """Where an activity's embedding calls are checked and recorded: the store and budget of its
    `LlmClient`, so the budgets read one ledger."""

    store: CallStore
    budget: Budget
    scope: LlmScope
    tracer: LangfuseTracer | None = None
    on_tokens: Callable[[int], None] | None = None  # each call's prompt tokens (Cognee, #1124)

    @classmethod
    def of(cls, llm: LlmClient, scope: LlmScope) -> "EmbedMeter":
        return cls(llm.store, llm.budget, scope, llm.tracer)


_meter: ContextVar[EmbedMeter | None] = ContextVar("sbam_embed_meter", default=None)


@contextmanager
def metered(meter: EmbedMeter | None) -> Iterator[None]:
    """Embedding calls made inside this block are budget-checked and recorded with `meter`
    (None: not recorded)."""
    token = _meter.set(meter)
    try:
        yield
    finally:
        _meter.reset(token)


async def embed(
    settings: WorkerSettings,
    texts: Sequence[str],
    http: httpx.AsyncClient | None = None,
    *,
    meter: EmbedMeter | None = None,
) -> list[list[float]]:
    """One vector per text, in order."""
    vectors, _ = await _embed_answered(settings, texts, http, meter or _meter.get())
    return vectors


async def _post(
    client: httpx.AsyncClient, url: str, batch: list[str], settings: WorkerSettings
) -> tuple[list[list[float]], str, int, float]:
    """One Bifrost call: the vectors, the answering model, prompt tokens and the reported cost."""
    try:
        response = await client.post(
            url, json={"model": EMBED_ALIAS, "input": batch}, timeout=settings.llm_timeout_seconds
        )
    except httpx.HTTPError as exc:
        raise LlmTransportError(f"{type(exc).__name__} calling Bifrost") from exc
    if response.status_code != 200:
        # keep Bifrost's no-credit code (only that fixed marker) so Cognee's build stops at once
        credit = f" ({CREDIT_MARKER})" if credit_refused(response.text) else ""
        raise LlmTransportError(f"Bifrost answered {response.status_code} to embeddings{credit}")
    try:
        body = response.json()
        data = sorted(body["data"], key=lambda d: d["index"])
        vectors = [[float(x) for x in d["embedding"]] for d in data]
        usage = body.get("usage") or {}
        tokens, cost = int(usage.get("prompt_tokens") or 0), _cost(usage.get("cost"))
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise LlmTransportError("Bifrost answered embeddings with an unreadable body") from exc
    if len(vectors) != len(batch):
        raise LlmTransportError("Bifrost answered a different number of embeddings")
    return vectors, str(body.get("model") or ""), tokens, cost


async def _embed_answered(
    settings: WorkerSettings,
    texts: Sequence[str],
    http: httpx.AsyncClient | None,
    meter: EmbedMeter | None,
    cached: int = 0,
) -> tuple[list[list[float]], set[str]]:
    """One vector per text, in order, and the models that answered. With a meter, each call is
    budget-checked first and writes one row; `cached` (the cache hits) goes on the first row."""
    url = f"{str(settings.bifrost_url).rstrip('/')}/v1/embeddings"
    out: list[list[float]] = []
    models: set[str] = set()
    client = shared_client() if http is None else http  # one keep-alive pool, not one per call
    for start in range(0, len(texts), BATCH):
        batch = [text[:MAX_INPUT_CHARS] for text in texts[start : start + BATCH]]
        if meter is not None:
            await meter.budget.check(meter.scope, EMBED_ALIAS)
            await meter.budget.check_tokens(meter.scope, EMBED_ALIAS)
        started = datetime.now(UTC)
        manifest = {"embed": {"texts": len(batch), "cached": cached if start == 0 else 0}}
        try:
            vectors, model, tokens, cost = await _post(client, url, batch, settings)
        except LlmTransportError as exc:
            if meter is not None:
                await _record(meter, EMBED_ALIAS, 0, 0.0, started, manifest, str(exc))
            raise
        if meter is not None:
            await _record(meter, model or EMBED_ALIAS, tokens, cost, started, manifest)
            if meter.on_tokens is not None:
                meter.on_tokens(tokens)
        models.add(model)
        out.extend(vectors)
    return out, models


async def _record(
    meter: EmbedMeter,
    model: str,
    tokens: int,
    cost: float,
    started: datetime,
    manifest: dict[str, Any],
    error: str | None = None,
) -> None:
    await record_call(
        meter.store,
        meter.budget,
        alias=EMBED_ALIAS,
        model=model,
        call_type="embedding",
        tokens_in=tokens,
        tokens_out=0,
        reported_cost=cost,
        started=started,
        ended=datetime.now(UTC),
        tracer=meter.tracer,
        scope=meter.scope,
        prompt_id="embed",
        manifest=manifest,
        error=error,
    )


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def pack(vector: Sequence[float]) -> bytes:
    """float32 little-endian, the stored form (`embedding_cache.vector`)."""
    return struct.pack(f"<{len(vector)}f", *vector)


def unpack(data: bytes) -> list[float]:
    return list(struct.unpack(f"<{len(data) // 4}f", data))


def _pinned(model: str) -> bool:
    """`openai/text-embedding-3-small` (through OpenRouter) is the same model."""
    return model.removeprefix("openai/") == EMBED_MODEL


class VectorCache(Protocol):
    """Where `embed_cached` keeps vectors (the tenant's `embedding_cache`; a dict in tests)."""

    def get(self, shas: Sequence[str]) -> dict[str, list[float]]: ...

    def put(
        self, rows: Sequence[tuple[str, list[float]]], document_version_id: uuid.UUID | None
    ) -> None: ...


@dataclass(frozen=True)
class SqlVectorCache:
    """One PROJECT's rows in `embedding_cache`, each read or write in its own short transaction."""

    sessions: sessionmaker[Any]
    tenant_id: uuid.UUID
    project_id: uuid.UUID

    def get(self, shas: Sequence[str]) -> dict[str, list[float]]:
        with self.sessions() as session:
            repo = EmbeddingCacheRepository(session, TenantContext(self.tenant_id, self.project_id))
            found = repo.vectors(shas, EMBED_MODEL, EMBED_DIMS)
        return {sha: unpack(data) for sha, data in found.items()}

    def put(
        self, rows: Sequence[tuple[str, list[float]]], document_version_id: uuid.UUID | None
    ) -> None:
        with self.sessions() as session:
            repo = EmbeddingCacheRepository(session, TenantContext(self.tenant_id, self.project_id))
            packed = [(sha, pack(vector)) for sha, vector in rows]
            repo.put_many(packed, EMBED_MODEL, EMBED_DIMS, document_version_id)
            session.commit()


async def embed_cached(
    settings: WorkerSettings,
    texts: Sequence[str],
    cache: VectorCache,
    *,
    document_version_id: uuid.UUID | None = None,
    store: bool = True,
    http: httpx.AsyncClient | None = None,
    meter: EmbedMeter | None = None,
) -> list[list[float]]:
    """One vector per text, in order. Texts already in `cache` make no call; the others are
    embedded once each (duplicates included once) and stored, unless another model answered or
    `store` is False (a caller that cannot say which document a text is from, so the purge could
    not find its row)."""
    shas = [text_sha256(text) for text in texts]
    found = await asyncio.to_thread(cache.get, shas)
    missing = {sha: text for sha, text in zip(shas, texts, strict=True) if sha not in found}
    if missing:
        vectors, models = await _embed_answered(
            settings, list(missing.values()), http, meter or _meter.get(), cached=len(found)
        )
        new = list(zip(missing, vectors, strict=True))
        pinned = all(_pinned(m) for m in models) and all(len(v) == EMBED_DIMS for v in vectors)
        if store and pinned:
            await asyncio.to_thread(cache.put, new, document_version_id)
        found.update(new)
    return [found[sha] for sha in shas]
