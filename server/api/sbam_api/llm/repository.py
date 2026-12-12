"""Tenant- and project-scoped `llm_calls` access (E6.1). Rows are only ever added: a call is
history."""

import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, delete, func, or_, select, text, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sbam_api.core.ids import uuid7
from sbam_api.db.base import utcnow
from sbam_api.db.repository import TenantContext, TenantScopedRepository
from sbam_api.ingest.models import DocumentVersion
from sbam_api.llm.models import (
    SOURCE_PROJECT_DOCUMENTS,
    EmbeddingCacheEntry,
    LlmBudgetReservation,
    LlmCall,
    LlmCallStatus,
    LlmDerivative,
    LlmDerivativeSource,
    LlmInflight,
    LlmSourceEpoch,
)


class LlmCallRepository(TenantScopedRepository[LlmCall]):
    model = LlmCall

    def insert(self, values: dict[str, Any]) -> LlmCall:
        """The tenant and project always come from the context, never from `values`."""
        row = LlmCall(**{**values, "tenant_id": self.ctx.tenant_id})
        if self.ctx.project_id is not None:
            row.project_id = self.ctx.project_id
        self.session.add(row)
        self.session.flush()
        return row

    def cached(
        self, temporal_workflow_id: str, activity_id: str, activity_attempt: int, prompt_id: str
    ) -> LlmCall | None:
        """The SUCCEEDED row of this activity attempt, if a replay can reuse it."""
        query = (
            self._scoped()
            .where(
                LlmCall.temporal_workflow_id == temporal_workflow_id,
                LlmCall.activity_id == activity_id,
                LlmCall.activity_attempt == activity_attempt,
                LlmCall.prompt_id == prompt_id,
                LlmCall.status == LlmCallStatus.SUCCEEDED,
                LlmCall.output.is_not(None),
            )
            .order_by(LlmCall.id.desc())
            .limit(1)
        )
        return self.session.scalars(query).one_or_none()

    def for_activity(self, temporal_workflow_id: str, activity_id: str) -> list[LlmCall]:
        query = (
            self._scoped()
            .where(
                LlmCall.temporal_workflow_id == temporal_workflow_id,
                LlmCall.activity_id == activity_id,
            )
            .order_by(LlmCall.id)
        )
        return list(self.session.scalars(query))

    def of_build(self, build_id: str) -> list[Any]:
        """(activity_id, alias, status, tokens_in, tokens_out, cost_usd, created_at) of every call
        attempt of one build workflow (#926), oldest first. No prompt, output or error text."""
        query = (
            select(
                LlmCall.activity_id,
                LlmCall.alias,
                LlmCall.status,
                LlmCall.tokens_in,
                LlmCall.tokens_out,
                LlmCall.cost_usd,
                LlmCall.created_at,
            )
            .where(
                LlmCall.tenant_id == self.ctx.tenant_id,
                LlmCall.project_id == self.ctx.project_id,
                LlmCall.temporal_workflow_id == build_id,
                LlmCall.deleted_at.is_(None),
            )
            .order_by(LlmCall.id)
        )
        return list(self.session.execute(query))

    def usage_by_alias(self) -> list[tuple[str, int, int, int, int, Decimal]]:
        """(alias, calls, failed, tokens_in, tokens_out, cost) per model alias in scope, dearest
        first. Same scope and the same billed-attempts rule as `spent`."""
        cost = func.coalesce(func.sum(LlmCall.cost_usd), 0)
        query = (
            select(
                LlmCall.alias,
                func.count(),
                func.count().filter(LlmCall.status != "SUCCEEDED"),
                func.coalesce(func.sum(LlmCall.tokens_in), 0),
                func.coalesce(func.sum(LlmCall.tokens_out), 0),
                cost,
            )
            .where(LlmCall.tenant_id == self.ctx.tenant_id, LlmCall.deleted_at.is_(None))
            .group_by(LlmCall.alias)
            .order_by(cost.desc(), LlmCall.alias)
        )
        if self.ctx.project_id is not None:
            query = query.where(LlmCall.project_id == self.ctx.project_id)
        return [
            (str(a), int(n), int(bad), int(tin), int(tout), Decimal(str(c)))
            for a, n, bad, tin, tout, c in self.session.execute(query)
        ]

    def spent(self) -> Decimal:
        """Total `cost_usd` of every attempt in scope: the project's when the context names one,
        else the whole tenant's. Failed attempts count: they were billed."""
        query = select(func.coalesce(func.sum(LlmCall.cost_usd), 0)).where(
            LlmCall.tenant_id == self.ctx.tenant_id, LlmCall.deleted_at.is_(None)
        )
        if self.ctx.project_id is not None:
            query = query.where(LlmCall.project_id == self.ctx.project_id)
        return Decimal(str(self.session.scalar(query) or 0))

    def spent_for_workflow(self, temporal_workflow_id: str) -> Decimal:
        """Total `cost_usd` of every attempt recorded under one Temporal workflow id in the
        project (#926: a build's own spend). Failed attempts count: they were billed."""
        query = select(func.coalesce(func.sum(LlmCall.cost_usd), 0)).where(
            LlmCall.tenant_id == self.ctx.tenant_id,
            LlmCall.project_id == self.ctx.project_id,
            LlmCall.temporal_workflow_id == temporal_workflow_id,
            LlmCall.deleted_at.is_(None),
        )
        return Decimal(str(self.session.scalar(query) or 0))

    def tokens(self, aliases: frozenset[str], *, inside: bool) -> int:
        """Tokens (in + out) of every attempt of the project whose alias is in `aliases` (`inside`)
        or not. Failed attempts count: the provider billed them. The project is the context's."""
        query = select(func.coalesce(func.sum(LlmCall.tokens_in + LlmCall.tokens_out), 0)).where(
            LlmCall.tenant_id == self.ctx.tenant_id,
            LlmCall.project_id == self.ctx.project_id,
            LlmCall.deleted_at.is_(None),
            LlmCall.alias.in_(aliases) if inside else LlmCall.alias.not_in(aliases),
        )
        return int(self.session.scalar(query) or 0)

    def tokens_for_workflow(self, temporal_workflow_id: str) -> int:
        """Tokens (in + out) of every attempt recorded under one Temporal workflow id of the
        project: one Sub-Skill build's own count (#776)."""
        query = select(func.coalesce(func.sum(LlmCall.tokens_in + LlmCall.tokens_out), 0)).where(
            LlmCall.tenant_id == self.ctx.tenant_id,
            LlmCall.project_id == self.ctx.project_id,
            LlmCall.temporal_workflow_id == temporal_workflow_id,
            LlmCall.deleted_at.is_(None),
        )
        return int(self.session.scalar(query) or 0)

    def has_workflow(self, temporal_workflow_id: str) -> bool:
        """Whether the project has any call under this Temporal workflow id (a raise names one)."""
        query = (
            select(LlmCall.id)
            .where(
                LlmCall.tenant_id == self.ctx.tenant_id,
                LlmCall.project_id == self.ctx.project_id,
                LlmCall.temporal_workflow_id == temporal_workflow_id,
                LlmCall.deleted_at.is_(None),
            )
            .limit(1)
        )
        return self.session.scalar(query) is not None

    def last_workflow(self, aliases: frozenset[str], *, inside: bool) -> str | None:
        """The Temporal workflow id of the project's latest call for these aliases (or all
        others): the build the meter names for a scope."""
        query = (
            select(LlmCall.temporal_workflow_id)
            .where(
                LlmCall.tenant_id == self.ctx.tenant_id,
                LlmCall.project_id == self.ctx.project_id,
                LlmCall.deleted_at.is_(None),
                LlmCall.alias.in_(aliases) if inside else LlmCall.alias.not_in(aliases),
            )
            .order_by(LlmCall.id.desc())
            .limit(1)
        )
        return self.session.scalar(query)

    def heaviest_build(self, build_prefix: str) -> tuple[str, int] | None:
        """(workflow id, tokens) of the Sub-Skill build with the most tokens in the project."""
        total = func.sum(LlmCall.tokens_in + LlmCall.tokens_out)
        query = (
            select(LlmCall.temporal_workflow_id, total)
            .where(
                LlmCall.tenant_id == self.ctx.tenant_id,
                LlmCall.project_id == self.ctx.project_id,
                LlmCall.deleted_at.is_(None),
                LlmCall.temporal_workflow_id.like(f"{build_prefix}%"),
            )
            .group_by(LlmCall.temporal_workflow_id)
            .order_by(total.desc())
            .limit(1)
        )
        row = self.session.execute(query).first()
        return None if row is None else (str(row[0]), int(row[1] or 0))


class LlmDerivativeRepository(TenantScopedRepository[LlmDerivative]):
    model = LlmDerivative

    def by_key(self, cache_key: str) -> LlmDerivative | None:
        query = self._scoped().where(LlmDerivative.cache_key == cache_key)
        return self.session.scalars(query).one_or_none()

    def invalidate(
        self, *, cache_key: str | None, prompt_id: str | None, prompt_version: str | None
    ) -> int:
        """Delete this tenant's matching answers; how many went. The next identical request is
        asked again. A cross-tenant key matches nothing (the query is tenant-scoped)."""
        query = delete(LlmDerivative).where(LlmDerivative.tenant_id == self.ctx.tenant_id)
        if cache_key is not None:
            query = query.where(LlmDerivative.cache_key == cache_key)
        if prompt_id is not None:
            query = query.where(LlmDerivative.prompt_id == prompt_id)
        if prompt_version is not None:
            query = query.where(LlmDerivative.prompt_version == prompt_version)
        result = self.session.execute(query.execution_options(synchronize_session=False))
        return int(getattr(result, "rowcount", 0) or 0)

    def hit(self, row: LlmDerivative) -> None:
        """Count a hit with an atomic UPDATE: concurrent hits must not trip the row-version
        check."""
        self.session.execute(
            update(LlmDerivative)
            .where(LlmDerivative.id == row.id)
            .values(hits=LlmDerivative.hits + 1, last_hit_at=utcnow())
            .execution_options(synchronize_session=False)
        )

    def put(
        self,
        values: dict[str, Any],
        *,
        replace: bool = False,
        sources: Sequence[tuple[str, str]] | None = None,
        epochs: Mapping[tuple[str, str], int] | None = None,
    ) -> bool:
        """Store an answer. An entry that is deleted, or `replace`, is overwritten; otherwise the
        first writer wins and this returns False.

        `values` must name the project (and, for a PRIVATE answer, the owner). `sources` are what
        the answer was derived from (default: the project's documents as a whole). `epochs` are the
        source epochs the writer read BEFORE it asked the model: if any source was deleted or
        restored since, the answer is stale and is NOT stored (returns False)."""
        project_id: uuid.UUID = values["project_id"]
        declared = tuple(sources) if sources else ((SOURCE_PROJECT_DOCUMENTS, str(project_id)),)
        if not self._fence_holds(project_id, declared, epochs):
            return False
        key = values["cache_key"]
        existing = self.session.scalars(
            select(LlmDerivative).where(
                LlmDerivative.tenant_id == self.ctx.tenant_id, LlmDerivative.cache_key == key
            )
        ).one_or_none()
        if existing is not None:
            if existing.deleted_at is None and not replace:
                return False
            for name, value in values.items():
                setattr(existing, name, value)
            existing.deleted_at = None
            self.session.flush()
            self._record_sources(existing, declared)
            return True
        row = LlmDerivative(**{**values, "tenant_id": self.ctx.tenant_id})
        try:
            with self.session.begin_nested():
                self.session.add(row)
                self.session.flush()
                self._record_sources(row, declared)
        except IntegrityError:
            return False
        return True

    # --- lineage ----------------------------------------------------------------------------

    def _lock(self, kind_ids: Sequence[tuple[str, str]], *, exclusive: bool) -> None:
        """Serialize publication against deletion per source (PostgreSQL advisory transaction
        locks, always taken in sorted order so two callers cannot deadlock). A no-op on SQLite."""
        if self.session.get_bind().dialect.name != "postgresql":
            return
        function = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
        for kind, source_id in sorted(set(kind_ids)):
            self.session.execute(
                text(f"SELECT {function}(hashtextextended(:k, 0))"),
                {"k": f"{self.ctx.tenant_id}:{kind}:{source_id}"},
            )

    def epochs(self, sources: Sequence[tuple[str, str]]) -> dict[tuple[str, str], int]:
        """Current epoch per source (0 = never retired); read BEFORE asking the model."""
        wanted = set(sources)
        if not wanted:
            return {}
        rows = self.session.execute(
            select(
                LlmSourceEpoch.source_kind, LlmSourceEpoch.source_id, LlmSourceEpoch.epoch
            ).where(
                LlmSourceEpoch.tenant_id == self.ctx.tenant_id,
                LlmSourceEpoch.source_kind.in_({kind for kind, _ in wanted}),
                LlmSourceEpoch.source_id.in_({source_id for _, source_id in wanted}),
            )
        )
        found = {(kind, source_id): int(epoch) for kind, source_id, epoch in rows}
        return {pair: found.get(pair, 0) for pair in wanted}

    def _fence_holds(
        self,
        project_id: uuid.UUID,
        declared: Sequence[tuple[str, str]],
        epochs: Mapping[tuple[str, str], int] | None,
    ) -> bool:
        self._lock(declared, exclusive=False)  # held to commit: a deletion waits for this write
        if epochs is None:
            return True
        current = self.epochs(declared)
        return all(current.get(pair, 0) == epochs.get(pair, 0) for pair in declared)

    def _record_sources(self, row: LlmDerivative, declared: Sequence[tuple[str, str]]) -> None:
        self.session.execute(
            delete(LlmDerivativeSource).where(
                LlmDerivativeSource.tenant_id == self.ctx.tenant_id,
                LlmDerivativeSource.derivative_id == row.id,
            )
        )
        for kind, source_id in dict.fromkeys(declared):
            self.session.add(
                LlmDerivativeSource(
                    tenant_id=self.ctx.tenant_id,
                    project_id=row.project_id,
                    derivative_id=row.id,
                    source_kind=kind,
                    source_id=source_id,
                    row_version=1,
                )
            )
        self.session.flush()

    def retire_sources(self, project_id: uuid.UUID, kind: str, source_ids: Sequence[str]) -> int:
        """A source was deleted or restored: move its epoch (so in-flight writers cannot publish)
        and delete EXACTLY the answers derived from it. Returns how many answers went."""
        ids = sorted(set(source_ids))
        if not ids:
            return 0
        self._lock([(kind, i) for i in ids], exclusive=True)
        insert = (
            postgresql.insert
            if self.session.get_bind().dialect.name == "postgresql"
            else sqlite.insert
        )
        for source_id in ids:
            self.session.execute(
                insert(LlmSourceEpoch)
                .values(
                    id=uuid7(),
                    tenant_id=self.ctx.tenant_id,
                    project_id=project_id,
                    source_kind=kind,
                    source_id=source_id,
                    epoch=1,
                    row_version=1,
                    created_by="sbam-api",
                )
                .on_conflict_do_update(
                    index_elements=[
                        LlmSourceEpoch.tenant_id,
                        LlmSourceEpoch.source_kind,
                        LlmSourceEpoch.source_id,
                    ],
                    set_={"epoch": LlmSourceEpoch.epoch + 1},
                )
            )
        dependent = list(
            self.session.scalars(
                select(LlmDerivativeSource.derivative_id).where(
                    LlmDerivativeSource.tenant_id == self.ctx.tenant_id,
                    LlmDerivativeSource.project_id == project_id,
                    LlmDerivativeSource.source_kind == kind,
                    LlmDerivativeSource.source_id.in_(ids),
                )
            )
        )
        if not dependent:
            return 0
        # lineage rows explicitly (not only by ON DELETE CASCADE: SQLite does not enforce it)
        self.session.execute(
            delete(LlmDerivativeSource)
            .where(
                LlmDerivativeSource.tenant_id == self.ctx.tenant_id,
                LlmDerivativeSource.derivative_id.in_(dependent),
            )
            .execution_options(synchronize_session=False)
        )
        result = self.session.execute(
            delete(LlmDerivative)
            .where(LlmDerivative.tenant_id == self.ctx.tenant_id, LlmDerivative.id.in_(dependent))
            .execution_options(synchronize_session=False)
        )
        return int(getattr(result, "rowcount", 0) or 0)


class LlmInflightRepository(TenantScopedRepository[LlmInflight]):
    """The lease on a cache key (#419). Each method is ONE statement, so it is atomic. On
    PostgreSQL the lease is judged by the database's own `now()`, so worker clocks do not matter;
    SQLite (unit tests) uses this process's clock."""

    model = LlmInflight

    def _postgres(self) -> bool:
        return bool(self.session.get_bind().dialect.name == "postgresql")

    def _now(self) -> Any:
        return func.now() if self._postgres() else utcnow()

    def claim(self, cache_key: str, owner: str, lease_s: float) -> bool:
        """True when `owner` now holds the key: no one held it, or the holder's lease had expired
        (taken over by compare-and-set)."""
        insert = postgresql.insert if self._postgres() else sqlite.insert
        expires = self._now() + timedelta(seconds=lease_s)
        insert_row = insert(LlmInflight).values(
            id=uuid7(),
            tenant_id=self.ctx.tenant_id,
            cache_key=cache_key,
            owner=owner,
            lease_expires_at=expires,
            row_version=1,
            created_by="sbam-worker",
        )
        upsert = insert_row.on_conflict_do_update(
            index_elements=[LlmInflight.tenant_id, LlmInflight.cache_key],
            set_={"owner": owner, "lease_expires_at": expires},
            where=LlmInflight.lease_expires_at < self._now(),
        ).returning(LlmInflight.owner)
        return self.session.execute(upsert).scalar_one_or_none() == owner

    def extend(self, cache_key: str, owner: str, lease_s: float) -> bool:
        """Push the lease out; False when `owner` no longer holds the key."""
        result = self.session.execute(
            update(LlmInflight)
            .where(
                LlmInflight.tenant_id == self.ctx.tenant_id,
                LlmInflight.cache_key == cache_key,
                LlmInflight.owner == owner,
            )
            .values(lease_expires_at=self._now() + timedelta(seconds=lease_s))
            .execution_options(synchronize_session=False)
        )
        return bool(getattr(result, "rowcount", 0))

    def release(self, cache_key: str, owner: str) -> None:
        """Drop the hold; a no-op for anyone but its owner."""
        self.session.execute(
            delete(LlmInflight)
            .where(
                LlmInflight.tenant_id == self.ctx.tenant_id,
                LlmInflight.cache_key == cache_key,
                LlmInflight.owner == owner,
            )
            .execution_options(synchronize_session=False)
        )


class LlmBudgetReservationRepository(TenantScopedRepository[LlmBudgetReservation]):
    """Estimated cost held against the USD budgets while a call runs (#419). `reserve` is ONE short
    transaction: it counts recorded spend plus live reservations, refuses or inserts, and the
    caller commits. Never hold it across the model call."""

    model = LlmBudgetReservation

    def _postgres(self) -> bool:
        return bool(self.session.get_bind().dialect.name == "postgresql")

    def _now(self) -> Any:
        return func.now() if self._postgres() else utcnow()

    def _reserved(self, *, workflow_id: str | None = None, project: bool = False) -> Decimal:
        """Live (unexpired) reservations in the tenant, narrowed to the project or one workflow."""
        query = select(func.coalesce(func.sum(LlmBudgetReservation.amount_usd), 0)).where(
            LlmBudgetReservation.tenant_id == self.ctx.tenant_id,
            LlmBudgetReservation.expires_at > self._now(),
        )
        if project:
            query = query.where(LlmBudgetReservation.project_id == self.ctx.project_id)
        if workflow_id is not None:
            query = query.where(LlmBudgetReservation.temporal_workflow_id == workflow_id)
        return Decimal(str(self.session.scalar(query) or 0))

    def reserve(
        self,
        owner: str,
        workflow_id: str,
        amount: Decimal,
        lease_s: float,
        *,
        build_cap: Decimal | None,
        project_cap: Decimal | None,
        tenant_cap: Decimal | None,
    ) -> str | None:
        """None when `amount` is now reserved; else why it was refused (nothing is inserted).
        A limit refuses when recorded spend + live reservations + `amount` reach it."""
        if self._postgres():
            # ponytail: tenant-wide lock, held for this transaction only (milliseconds); per-project
            # keys if contention ever shows.
            self.session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"llm-budget:{self.ctx.tenant_id}"},
            )
        calls = LlmCallRepository(self.session, self.ctx)
        tenant_calls = LlmCallRepository(self.session, TenantContext(self.ctx.tenant_id, None))
        checks: tuple[
            tuple[Decimal | None, str, str, Callable[[], Decimal], Callable[[], Decimal]], ...
        ] = (
            (
                build_cap,
                "this build",
                "per-build budget",
                lambda: calls.spent_for_workflow(workflow_id),
                lambda: self._reserved(workflow_id=workflow_id, project=True),
            ),
            (
                project_cap,
                "the project",
                "LLM budget",
                calls.spent,
                lambda: self._reserved(project=True),
            ),
            (
                tenant_cap,
                "the tenant",
                "LLM budget",
                tenant_calls.spent,
                self._reserved,
            ),
        )
        for cap, who, what, spent_of, reserved_of in checks:
            if cap is None:
                continue
            spent, reserved = spent_of(), reserved_of()
            if spent + reserved + amount >= cap:
                return (
                    f"{who} has spent ${spent:.4f} of its ${cap:.4f} {what}, ${reserved:.4f} more "
                    f"is reserved by calls in flight, and this call needs about ${amount:.4f}"
                )
        self.add(
            LlmBudgetReservation(
                temporal_workflow_id=workflow_id,
                owner=owner,
                amount_usd=amount,
                expires_at=self._now() + timedelta(seconds=lease_s),
                created_by="sbam-worker",
            )
        )
        return None

    def release(self, owner: str) -> None:
        """Drop the owner's reservation: its actual cost is in `llm_calls` by now."""
        self.session.execute(
            delete(LlmBudgetReservation)
            .where(
                LlmBudgetReservation.tenant_id == self.ctx.tenant_id,
                LlmBudgetReservation.owner == owner,
            )
            .execution_options(synchronize_session=False)
        )


def delete_unused_derivatives(session: Session, cutoff: datetime, limit: int) -> int:
    """System job only (#497): hard-delete up to `limit` cached answers whose last use is before
    `cutoff`, in every tenant; the number removed. Last use is `last_hit_at`, else the row's
    `created_at`, so a hit keeps an answer alive. Soft-deleted rows count too: they still hold the
    text. The caller commits."""
    last_use = func.coalesce(LlmDerivative.last_hit_at, LlmDerivative.created_at)
    ids = select(LlmDerivative.id).where(last_use < cutoff).order_by(last_use).limit(limit)
    result = session.execute(
        delete(LlmDerivative)
        .where(LlmDerivative.id.in_(ids))
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount)  # type: ignore[attr-defined]


class EmbeddingCacheRepository(TenantScopedRepository[EmbeddingCacheEntry]):
    """The project's cached embedding vectors (#1016, ADR 0046; scoped by authority, C4b).

    Built with a context that names the project: every read and write is for that project only, and
    a PRIVATE vector is read by its owner only. Rows are added, read and retired, never changed: the
    first vector stored for a key is the one kept."""

    model = EmbeddingCacheEntry
    LOOKUP_BATCH = 500  # keys per IN (...) list

    def _project(self) -> uuid.UUID:
        if self.ctx.project_id is None:
            raise ValueError("the embedding cache is project scoped")
        return self.ctx.project_id

    def vectors(
        self,
        shas: Iterable[str],
        model: str,
        dims: int,
        owner_user_id: uuid.UUID | None = None,
    ) -> dict[str, bytes]:
        """The stored vectors among `shas` for this model and size, by text sha256: the project's
        shared ones and, for a named owner, that owner's private ones."""
        project = self._project()
        wanted = list(dict.fromkeys(shas))
        found: dict[str, bytes] = {}
        visible = EmbeddingCacheEntry.visibility == "PROJECT"
        if owner_user_id is not None:
            visible = or_(
                visible,
                and_(
                    EmbeddingCacheEntry.visibility == "PRIVATE",
                    EmbeddingCacheEntry.owner_user_id == owner_user_id,
                ),
            )
        for start in range(0, len(wanted), self.LOOKUP_BATCH):
            query = select(EmbeddingCacheEntry.text_sha256, EmbeddingCacheEntry.vector).where(
                EmbeddingCacheEntry.tenant_id == self.ctx.tenant_id,
                EmbeddingCacheEntry.project_id == project,
                visible,
                EmbeddingCacheEntry.text_sha256.in_(wanted[start : start + self.LOOKUP_BATCH]),
                EmbeddingCacheEntry.model == model,
                EmbeddingCacheEntry.dims == dims,
                EmbeddingCacheEntry.deleted_at.is_(None),
            )
            found.update({sha: bytes(vector) for sha, vector in self.session.execute(query)})
        return found

    def put_many(
        self,
        rows: Sequence[tuple[str, bytes]],
        model: str,
        dims: int,
        document_version_id: uuid.UUID | None,
        owner_user_id: uuid.UUID | None = None,
    ) -> None:
        """Store (text sha256, vector) pairs for this project; a key already stored (a concurrent
        writer) is kept. A vector of a document version is stored only while that version is LIVE,
        read under a shared row lock in this transaction: the delete flips the version's state (and
        retires its vectors) in its own transaction, so a writer either commits first and is retired
        by the delete, or sees the deleted version and stores nothing. A late writer can never
        publish a vector of a document that has been deleted or purged."""
        if not rows:
            return
        project = self._project()
        if document_version_id is not None:
            live = self.session.execute(
                select(DocumentVersion.id)
                .where(
                    DocumentVersion.tenant_id == self.ctx.tenant_id,
                    DocumentVersion.project_id == project,
                    DocumentVersion.id == document_version_id,
                    DocumentVersion.state.notin_(["DELETED", "PURGED"]),
                )
                .with_for_update(read=True)
            ).first()
            if live is None:
                return
        postgres = self.session.get_bind().dialect.name == "postgresql"
        insert = postgresql.insert if postgres else sqlite.insert
        statement = insert(EmbeddingCacheEntry).values(
            [
                {
                    "id": uuid7(),
                    "tenant_id": self.ctx.tenant_id,
                    "project_id": project,
                    "visibility": "PROJECT" if owner_user_id is None else "PRIVATE",
                    "owner_user_id": owner_user_id,
                    "text_sha256": sha,
                    "model": model,
                    "dims": dims,
                    "vector": vector,
                    "document_version_id": document_version_id,
                    "row_version": 1,
                    "created_by": "sbam-worker",
                }
                for sha, vector in dict(rows).items()
            ]
        )
        self.session.execute(statement.on_conflict_do_nothing())  # either scope's unique index

    def purge_versions(self, version_ids: Sequence[uuid.UUID]) -> int:
        """Delete the vectors of these document versions; how many went."""
        if not version_ids:
            return 0
        result = self.session.execute(
            delete(EmbeddingCacheEntry)
            .where(
                EmbeddingCacheEntry.tenant_id == self.ctx.tenant_id,
                EmbeddingCacheEntry.document_version_id.in_(list(version_ids)),
            )
            .execution_options(synchronize_session=False)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    def purge_project(self) -> int:
        """Delete every vector of this project (a project-wide source change or its removal)."""
        result = self.session.execute(
            delete(EmbeddingCacheEntry)
            .where(
                EmbeddingCacheEntry.tenant_id == self.ctx.tenant_id,
                EmbeddingCacheEntry.project_id == self._project(),
            )
            .execution_options(synchronize_session=False)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    def purge_owner(self, owner_user_id: uuid.UUID) -> int:
        """Delete a user's PRIVATE vectors (their erasure request or leaving)."""
        result = self.session.execute(
            delete(EmbeddingCacheEntry)
            .where(
                EmbeddingCacheEntry.tenant_id == self.ctx.tenant_id,
                EmbeddingCacheEntry.visibility == "PRIVATE",
                EmbeddingCacheEntry.owner_user_id == owner_user_id,
            )
            .execution_options(synchronize_session=False)
        )
        return int(getattr(result, "rowcount", 0) or 0)
