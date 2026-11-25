"""Embeddings through Bifrost's `sbam-embed` alias (E6.2: ranking chunks when a bundle is too big).

The same route Cognee uses (#259), so the mock provider answers it in CI with deterministic
vectors. Vectors are only used to order chunks inside one activity, never stored, and the texts
are already the project's own bundle; no `llm_calls` row is written (nothing is generated).
Failures are `LlmTransportError` (retryable), like the chat route's.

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
from collections.abc import Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any, Final, Protocol

import httpx
from sbam_api.db.repository import TenantContext
from sbam_api.llm.repository import EmbeddingCacheRepository
from sqlalchemy.orm import sessionmaker

from sbam_workers.llm.client import LlmTransportError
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


async def embed(
    settings: WorkerSettings, texts: Sequence[str], http: httpx.AsyncClient | None = None
) -> list[list[float]]:
    """One vector per text, in order."""
    vectors, _ = await _embed_answered(settings, texts, http)
    return vectors


async def _embed_answered(
    settings: WorkerSettings, texts: Sequence[str], http: httpx.AsyncClient | None
) -> tuple[list[list[float]], set[str]]:
    """One vector per text, in order, and the models that answered."""
    url = f"{str(settings.bifrost_url).rstrip('/')}/v1/embeddings"
    out: list[list[float]] = []
    models: set[str] = set()
    async with httpx.AsyncClient() if http is None else nullcontext(http) as client:
        for start in range(0, len(texts), BATCH):
            batch = [text[:MAX_INPUT_CHARS] for text in texts[start : start + BATCH]]
            try:
                response = await client.post(
                    url,
                    json={"model": EMBED_ALIAS, "input": batch},
                    timeout=settings.llm_timeout_seconds,
                )
            except httpx.HTTPError as exc:
                raise LlmTransportError(f"{type(exc).__name__} calling Bifrost") from exc
            if response.status_code != 200:
                raise LlmTransportError(f"Bifrost answered {response.status_code} to embeddings")
            try:
                body = response.json()
                models.add(str(body.get("model") or ""))
                data = sorted(body["data"], key=lambda d: d["index"])
                vectors = [[float(x) for x in d["embedding"]] for d in data]
            except (KeyError, TypeError, ValueError) as exc:
                raise LlmTransportError(
                    "Bifrost answered embeddings with an unreadable body"
                ) from exc
            if len(vectors) != len(batch):
                raise LlmTransportError("Bifrost answered a different number of embeddings")
            out.extend(vectors)
    return out, models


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
    """One tenant's rows in `embedding_cache`, each read or write in its own short transaction."""

    sessions: sessionmaker[Any]
    tenant_id: uuid.UUID

    def get(self, shas: Sequence[str]) -> dict[str, list[float]]:
        with self.sessions() as session:
            repo = EmbeddingCacheRepository(session, TenantContext(self.tenant_id))
            found = repo.vectors(shas, EMBED_MODEL, EMBED_DIMS)
        return {sha: unpack(data) for sha, data in found.items()}

    def put(
        self, rows: Sequence[tuple[str, list[float]]], document_version_id: uuid.UUID | None
    ) -> None:
        with self.sessions() as session:
            repo = EmbeddingCacheRepository(session, TenantContext(self.tenant_id))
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
) -> list[list[float]]:
    """One vector per text, in order. Texts already in `cache` make no call; the others are
    embedded once each (duplicates included once) and stored, unless another model answered or
    `store` is False (a caller that cannot say which document a text is from, so the purge could
    not find its row)."""
    shas = [text_sha256(text) for text in texts]
    found = await asyncio.to_thread(cache.get, shas)
    missing = {sha: text for sha, text in zip(shas, texts, strict=True) if sha not in found}
    if missing:
        vectors, models = await _embed_answered(settings, list(missing.values()), http)
        new = list(zip(missing, vectors, strict=True))
        pinned = all(_pinned(m) for m in models) and all(len(v) == EMBED_DIMS for v in vectors)
        if store and pinned:
            await asyncio.to_thread(cache.put, new, document_version_id)
        found.update(new)
    return [found[sha] for sha in shas]
