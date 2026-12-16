"""`llm_calls`: one row per call attempt, failures included (TD §5.4, §7.8, issue E6.1).

A row records what was asked (alias, prompt id/version/sha256, context manifest), who answered (the
model that really answered, which after a Bifrost failover is the fallback), what it cost and how it
ended. `(temporal_workflow_id, activity_id, activity_attempt)` is the replay key: a SUCCEEDED row
for it holds the
validated output, so an activity replayed after a worker crash reuses it and is not billed twice.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    column,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, ProjectOwned, TenantOwned, scope_key, status_check

Json = JSON().with_variant(JSONB(), "postgresql")


class LlmCallStatus(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    SCHEMA_INVALID = "SCHEMA_INVALID"
    FAILED = "FAILED"


class LlmCall(ProjectOwned, Base):
    __tablename__ = "llm_calls"
    __table_args__ = (
        status_check(LlmCallStatus),
        Index(
            "ix_llm_calls_temporal_workflow_id_activity_id", "temporal_workflow_id", "activity_id"
        ),
        scope_key(),
    )

    alias: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(200))
    prompt_id: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(40))
    prompt_sha256: Mapped[str] = mapped_column(String(64))
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal(0))
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    attempt: Mapped[int] = mapped_column(Integer)  # 1-based: the call, then each schema re-ask
    status: Mapped[str] = mapped_column(String(20))
    trace_id: Mapped[str] = mapped_column(String(64))
    context_manifest: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    correlation_id: Mapped[str] = mapped_column(String(100))
    # The replay key: which activity, and which Temporal attempt of it, made the call.
    temporal_workflow_id: Mapped[str] = mapped_column(String(255))
    activity_id: Mapped[str] = mapped_column(String(255))
    activity_attempt: Mapped[int] = mapped_column(Integer)
    # The validated output of a SUCCEEDED row (platform fields are refused by the output model).
    output: Mapped[dict[str, Any] | None] = mapped_column(Json)
    error: Mapped[str | None] = mapped_column(Text)  # validation locations or transport reason


class DerivativeVisibility(StrEnum):
    PROJECT = "PROJECT"  # any authorized member of the project may be served this answer
    PRIVATE = "PRIVATE"  # only the owning user (a draft, a personal chat) may be served it


class LlmDerivative(ProjectOwned, Base):
    """`llm_derivatives`: a validated answer, addressed by what was asked AND for whom (LLM cost
    control with authority lineage).

    `cache_key` is the SHA-256 of the exact messages sent (prompt text and version, output schema,
    every document and image), the alias, and the authorization scope the answer was produced in
    (tenant, project, visibility, private owner). Identical input in ANOTHER project, or a private
    answer asked by another user, is therefore a different key: an answer produced under one
    authority is never served under another, and nothing crosses tenants.

    Lineage (`llm_derivative_sources`) records what the answer was derived from, so deleting or
    restoring ONE source removes exactly its derivatives instead of every cached answer of the
    project. An answer that declares no source depends on the project's documents as a whole
    (`SOURCE_PROJECT_DOCUMENTS`): conservative, never silently retained.
    """

    __tablename__ = "llm_derivatives"
    __table_args__ = (
        UniqueConstraint("tenant_id", "cache_key"),
        status_check(DerivativeVisibility, "visibility"),
        CheckConstraint(
            "(visibility = 'PRIVATE') = (owner_user_id IS NOT NULL)", name="private_has_owner"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "owner_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_llm_derivatives_tenant_owner",
            ondelete="RESTRICT",
        ),
    )

    cache_key: Mapped[str] = mapped_column(String(64))
    visibility: Mapped[str] = mapped_column(
        String(16), default=DerivativeVisibility.PROJECT.value, server_default="PROJECT"
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    alias: Mapped[str] = mapped_column(String(40))
    prompt_id: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(40))
    output: Mapped[dict[str, Any]] = mapped_column(Json)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)  # what the first call cost
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal(0))
    hits: Mapped[int] = mapped_column(Integer, default=0)  # each hit saves `cost_usd` again
    last_hit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


SOURCE_PROJECT_DOCUMENTS = "project_documents"  # the implicit dependency of an undeclared answer
SOURCE_DOCUMENT_VERSION = "document_version"


class LlmDerivativeSource(ProjectOwned, Base):
    """`llm_derivative_sources`: one row per source an answer was derived from."""

    __tablename__ = "llm_derivative_sources"
    __table_args__ = (
        UniqueConstraint("derivative_id", "source_kind", "source_id"),
        Index("ix_llm_derivative_sources_source", "tenant_id", "source_kind", "source_id"),
        ForeignKeyConstraint(
            ["derivative_id"],
            ["llm_derivatives.id"],
            name="fk_llm_derivative_sources_derivative",
            ondelete="CASCADE",
        ),
    )

    derivative_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    source_kind: Mapped[str] = mapped_column(String(40))
    source_id: Mapped[str] = mapped_column(String(64))


class LlmSourceEpoch(ProjectOwned, Base):
    """`llm_source_epochs`: a counter per source that moves whenever the source is deleted or
    restored. A writer reads the epoch before it asks the model and may publish its answer only if
    the epoch is unchanged (a stale-publication fence: an answer computed from material that was
    deleted meanwhile is never stored)."""

    __tablename__ = "llm_source_epochs"
    __table_args__ = (UniqueConstraint("tenant_id", "source_kind", "source_id"),)

    source_kind: Mapped[str] = mapped_column(String(40))
    source_id: Mapped[str] = mapped_column(String(64))
    epoch: Mapped[int] = mapped_column(Integer, default=0)


class LlmInflight(TenantOwned, Base):
    """`llm_inflight`: the hold on a `cache_key` while one caller asks the model (#419).

    The UNIQUE(tenant_id, cache_key) is the arbiter: one caller wins the claim, the others wait for
    its answer in `llm_derivatives`. The hold is a lease: a winner that dies loses it at
    `lease_expires_at` and a waiter takes over. Rows are deleted on release, never kept.
    """

    __tablename__ = "llm_inflight"
    __table_args__ = (UniqueConstraint("tenant_id", "cache_key"),)

    cache_key: Mapped[str] = mapped_column(String(64))
    owner: Mapped[str] = mapped_column(String(255))  # workflow / activity + one uuid per call
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LlmBudgetReservation(ProjectOwned, Base):
    """`llm_budget_reservations`: an estimated cost held against the USD budgets while a call runs
    (#419). Recorded spend only grows after the call, so concurrent calls would all pass the check;
    counting what is in flight makes the limit hold. Settling is deleting the row: the actual cost
    is in `llm_calls` by then. A crashed worker's row simply expires at `expires_at`.
    """

    __tablename__ = "llm_budget_reservations"
    __table_args__ = (
        Index("ix_llm_budget_reservations_tenant_id_project_id", "tenant_id", "project_id"),
        Index("ix_llm_budget_reservations_expires_at", "expires_at"),
    )

    temporal_workflow_id: Mapped[str] = mapped_column(String(255))
    owner: Mapped[str] = mapped_column(String(255))  # one per run() call
    amount_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EmbeddingCacheEntry(ProjectOwned, Base):
    """`embedding_cache`: one text's embedding vector, so the same text is embedded once (#1016,
    ADR 0046), now scoped by WHOSE authority produced it (C4b).

    A PROJECT vector is keyed by (tenant, project, text sha256, model, dimensions): nothing crosses
    tenants or projects, and a vector of another model or size is never served. A PRIVATE vector
    also names its `owner_user_id` and is served to that user only (the `llm_derivatives` shape).
    `vector` is float32 little-endian (`dims` x 4 bytes); similarity is computed in Python, so no
    vector index is needed. `document_version_id` is the source version whose text it is (None for
    a goal): the writer stores only while that version is live, and deleting, restoring or
    purging the version removes its rows.
    """

    __tablename__ = "embedding_cache"
    __table_args__ = (
        status_check(DerivativeVisibility, "visibility"),
        CheckConstraint(
            "(visibility = 'PRIVATE') = (owner_user_id IS NOT NULL)", name="private_has_owner"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "owner_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_embedding_cache_tenant_owner",
            ondelete="RESTRICT",
        ),
        Index(
            "uq_embedding_cache_project_scope",
            "tenant_id",
            "project_id",
            "text_sha256",
            "model",
            "dims",
            unique=True,
            postgresql_where=column("visibility") == "PROJECT",
            sqlite_where=column("visibility") == "PROJECT",
        ),
        Index(
            "uq_embedding_cache_private_scope",
            "tenant_id",
            "project_id",
            "owner_user_id",
            "text_sha256",
            "model",
            "dims",
            unique=True,
            postgresql_where=column("visibility") == "PRIVATE",
            sqlite_where=column("visibility") == "PRIVATE",
        ),
    )

    visibility: Mapped[str] = mapped_column(
        String(16), default=DerivativeVisibility.PROJECT.value, server_default="PROJECT"
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    text_sha256: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(200))
    dims: Mapped[int] = mapped_column(Integer)
    vector: Mapped[bytes] = mapped_column(LargeBinary)
    document_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
