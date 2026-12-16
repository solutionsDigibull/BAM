"""Where `llm_calls` rows are written and read (E6.1). The client talks to `CallStore`; production
uses
`SqlCallStore` over the API's tenant-scoped repository, tests can use the same class on SQLite."""

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Final, Protocol

from sbam_api.audit.repository import find_by_key, record
from sbam_api.db.repository import TenantContext
from sbam_api.db.routing import RoutedSessions
from sbam_api.llm.models import SOURCE_PROJECT_DOCUMENTS
from sbam_api.llm.repository import (
    LlmBudgetReservationRepository,
    LlmCallRepository,
    LlmDerivativeRepository,
    LlmInflightRepository,
)
from sbam_api.notifications.intent import append_intent
from sbam_api.notifications.service import Source, notify_project
from sbam_api.state_machine.service import SYSTEM_ACTOR_ID
from sbam_api.token_budget.repository import effective_caps
from sbam_contracts.budget import BudgetCaps
from sbam_contracts.notifications import NotificationType
from sqlalchemy.orm import Session, sessionmaker

from sbam_workers.llm.spend_metrics import record as record_cost

_ENTITY: Final = "project"
_BUDGET_ALERTED: Final = "LLM_BUDGET_ALERTED"  # audit (the intent's FK, routed path only)


@dataclass(frozen=True)
class LlmScope:
    """Who a call is for and which activity attempt makes it (the replay key)."""

    tenant_id: uuid.UUID
    project_id: uuid.UUID
    correlation_id: str
    temporal_workflow_id: str
    activity_id: str
    attempt: int = 1  # the Temporal activity attempt
    # Authority of the ANSWER (derived-data lineage): who may be served it and what it was derived
    # from. Defaults are the narrowest safe reading of a worker call: visible inside this project
    # only, derived from the project's documents as a whole. A caller that processes one document
    # declares it in `sources` (kind, id) so deleting that document removes exactly its answers.
    visibility: str = "PROJECT"
    owner_user_id: uuid.UUID | None = None
    sources: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Cached:
    llm_call_id: uuid.UUID
    trace_id: str
    output: dict[str, Any]


class CallStore(Protocol):
    def cached(self, scope: LlmScope, prompt_id: str) -> Cached | None: ...

    def add(self, scope: LlmScope, values: dict[str, Any]) -> uuid.UUID: ...

    def derivative(self, scope: LlmScope, cache_key: str) -> dict[str, Any] | None:
        """The stored answer for `cache_key` in the tenant (counting the hit), or None."""
        ...

    def put_derivative(
        self,
        scope: LlmScope,
        values: dict[str, Any],
        *,
        replace: bool = False,
        epochs: dict[tuple[str, str], int] | None = None,
    ) -> bool: ...

    def source_epochs(self, scope: LlmScope) -> dict[tuple[str, str], int]: ...

    def claim(self, scope: LlmScope, cache_key: str, owner: str, lease_s: float) -> bool:
        """Take the hold on `cache_key` (#419): True for exactly one caller at a time; a lease that
        expired can be taken over."""
        ...

    def extend(self, scope: LlmScope, cache_key: str, owner: str, lease_s: float) -> bool: ...

    def release(self, scope: LlmScope, cache_key: str, owner: str) -> None: ...

    def derivative_cost(self, scope: LlmScope, cache_key: str) -> Decimal | None:
        """What this exact input cost last time (no hit counted), or None: the reservation's
        estimate (#419)."""
        ...

    def reserve(
        self,
        scope: LlmScope,
        owner: str,
        amount: Decimal,
        lease_s: float,
        *,
        build_cap: Decimal | None,
        project_cap: Decimal | None,
        tenant_cap: Decimal | None,
    ) -> str | None:
        """Reserve `amount` against the USD limits in one short transaction: None when done, else
        why it was refused (#419)."""
        ...

    def release_reservation(self, scope: LlmScope, owner: str) -> None: ...

    def spent(self, scope: LlmScope, *, tenant: bool = False) -> Decimal:
        """Recorded spend of the scope's project, or of its whole tenant."""
        ...

    def spent_build(self, scope: LlmScope) -> Decimal:
        """Recorded spend of the build workflow in the scope (`temporal_workflow_id`), failed
        attempts included (#926)."""
        ...

    def tokens(self, scope: LlmScope, aliases: frozenset[str], *, inside: bool) -> int:
        """Tokens (in + out) recorded for the scope's project, for these aliases or all others."""
        ...

    def tokens_build(self, scope: LlmScope) -> int:
        """Tokens (in + out) recorded under the build workflow in the scope: one Sub-Skill build's
        own count (#776)."""
        ...

    def caps(self, scope: LlmScope) -> BudgetCaps:
        """The project's token caps: its own row, else the platform defaults (#776)."""
        ...

    def alert(
        self,
        scope: LlmScope,
        type: NotificationType,
        key: str,
        params: dict[str, object],
        *,
        level: str,
        scope_kind: str,
        used: int,
        cap: int,
        percent: int,
    ) -> None:
        """Tell the project's people once per `key` (a repeat writes nothing).

        `level`/`scope_kind`/`used`/`cap`/`percent` are the same alert, as bounded enum identifiers
        and counts: under routing, where a JOB principal can write neither `notifications` nor list
        members (C4a), these are what travels in the intent instead of `params`' rendered copy.
        """
        ...


class SqlCallStore:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self.sessions = sessions

    def cached(self, scope: LlmScope, prompt_id: str) -> Cached | None:
        with self.sessions() as session:
            row = LlmCallRepository(
                session, TenantContext(scope.tenant_id, scope.project_id)
            ).cached(scope.temporal_workflow_id, scope.activity_id, scope.attempt, prompt_id)
            if row is None or row.output is None:
                return None
            return Cached(row.id, row.trace_id, row.output)

    def add(self, scope: LlmScope, values: dict[str, Any]) -> uuid.UUID:
        with self.sessions() as session:
            row = LlmCallRepository(
                session, TenantContext(scope.tenant_id, scope.project_id)
            ).insert(
                {
                    **values,
                    "correlation_id": scope.correlation_id,
                    "temporal_workflow_id": scope.temporal_workflow_id,
                    "activity_id": scope.activity_id,
                    "activity_attempt": scope.attempt,
                    "created_by": "sbam-worker",
                }
            )
            session.commit()
            record_cost(row.alias, row.cost_usd)
            return row.id

    def derivative(self, scope: LlmScope, cache_key: str) -> dict[str, Any] | None:
        with self.sessions() as session:
            repo = LlmDerivativeRepository(session, TenantContext(scope.tenant_id, None))
            row = repo.by_key(cache_key)
            if row is None:
                return None
            repo.hit(row)
            session.commit()
            return row.output

    def put_derivative(
        self,
        scope: LlmScope,
        values: dict[str, Any],
        *,
        replace: bool = False,
        epochs: dict[tuple[str, str], int] | None = None,
    ) -> bool:
        """Store the answer under the scope's authority; False when it was not stored (a source was
        deleted or restored since `epochs` were read, or an entry already existed)."""
        with self.sessions() as session:
            repo = LlmDerivativeRepository(session, TenantContext(scope.tenant_id, None))
            stored = repo.put(
                {
                    **values,
                    "created_by": "sbam-worker",
                    "project_id": scope.project_id,
                    "visibility": scope.visibility,
                    "owner_user_id": scope.owner_user_id,
                },
                replace=replace,
                sources=scope.sources or None,
                epochs=epochs,
            )
            session.commit()
            return stored

    def source_epochs(self, scope: LlmScope) -> dict[tuple[str, str], int]:
        """The epochs of this scope's sources, read BEFORE the model is asked (the fence)."""
        declared = scope.sources or ((SOURCE_PROJECT_DOCUMENTS, str(scope.project_id)),)
        with self.sessions() as session:
            return LlmDerivativeRepository(session, TenantContext(scope.tenant_id, None)).epochs(
                declared
            )

    def claim(self, scope: LlmScope, cache_key: str, owner: str, lease_s: float) -> bool:
        with self.sessions() as session:
            won = LlmInflightRepository(session, TenantContext(scope.tenant_id, None)).claim(
                cache_key, owner, lease_s
            )
            session.commit()
            return won

    def extend(self, scope: LlmScope, cache_key: str, owner: str, lease_s: float) -> bool:
        with self.sessions() as session:
            held = LlmInflightRepository(session, TenantContext(scope.tenant_id, None)).extend(
                cache_key, owner, lease_s
            )
            session.commit()
            return held

    def release(self, scope: LlmScope, cache_key: str, owner: str) -> None:
        with self.sessions() as session:
            LlmInflightRepository(session, TenantContext(scope.tenant_id, None)).release(
                cache_key, owner
            )
            session.commit()

    def derivative_cost(self, scope: LlmScope, cache_key: str) -> Decimal | None:
        with self.sessions() as session:
            row = LlmDerivativeRepository(session, TenantContext(scope.tenant_id, None)).by_key(
                cache_key
            )
            return None if row is None else Decimal(str(row.cost_usd))

    def reserve(
        self,
        scope: LlmScope,
        owner: str,
        amount: Decimal,
        lease_s: float,
        *,
        build_cap: Decimal | None,
        project_cap: Decimal | None,
        tenant_cap: Decimal | None,
    ) -> str | None:
        with self.sessions() as session:
            refusal = LlmBudgetReservationRepository(
                session, TenantContext(scope.tenant_id, scope.project_id)
            ).reserve(
                owner,
                scope.temporal_workflow_id,
                amount,
                lease_s,
                build_cap=build_cap,
                project_cap=project_cap,
                tenant_cap=tenant_cap,
            )
            if refusal is None:
                session.commit()  # also ends the transaction that holds the advisory lock
            return refusal

    def release_reservation(self, scope: LlmScope, owner: str) -> None:
        with self.sessions() as session:
            LlmBudgetReservationRepository(
                session, TenantContext(scope.tenant_id, scope.project_id)
            ).release(owner)
            session.commit()

    def spent(self, scope: LlmScope, *, tenant: bool = False) -> Decimal:
        with self.sessions() as session:
            ctx = TenantContext(scope.tenant_id, None if tenant else scope.project_id)
            return LlmCallRepository(session, ctx).spent()

    def spent_build(self, scope: LlmScope) -> Decimal:
        with self.sessions() as session:
            ctx = TenantContext(scope.tenant_id, scope.project_id)
            return LlmCallRepository(session, ctx).spent_for_workflow(scope.temporal_workflow_id)

    def tokens(self, scope: LlmScope, aliases: frozenset[str], *, inside: bool) -> int:
        with self.sessions() as session:
            ctx = TenantContext(scope.tenant_id, scope.project_id)
            return LlmCallRepository(session, ctx).tokens(aliases, inside=inside)

    def tokens_build(self, scope: LlmScope) -> int:
        with self.sessions() as session:
            ctx = TenantContext(scope.tenant_id, scope.project_id)
            return LlmCallRepository(session, ctx).tokens_for_workflow(scope.temporal_workflow_id)

    def caps(self, scope: LlmScope) -> BudgetCaps:
        with self.sessions() as session:
            return effective_caps(session, scope.tenant_id, scope.project_id)

    def alert(
        self,
        scope: LlmScope,
        type: NotificationType,
        key: str,
        params: dict[str, object],
        *,
        level: str,
        scope_kind: str,
        used: int,
        cap: int,
        percent: int,
    ) -> None:
        with self.sessions() as session:
            if isinstance(self.sessions, RoutedSessions):
                # `notifications` is a PRIVATE-actor store and a JOB cannot list members (C4a):
                # append one INTENT (ids/counts only) and let the PRIVATE relay fan it out, same
                # as exports.
                audit = find_by_key(session, scope.tenant_id, _ENTITY, str(scope.project_id), key)
                if audit is None:
                    audit = record(
                        session,
                        tenant_id=scope.tenant_id,
                        actor_id=SYSTEM_ACTOR_ID,
                        action=_BUDGET_ALERTED,
                        entity_type=_ENTITY,
                        entity_id=str(scope.project_id),
                        correlation_id=scope.correlation_id,
                        after={"level": level, "scope_kind": scope_kind, "used": used, "cap": cap},
                        idempotency_key=key,
                    )
                append_intent(
                    session,
                    tenant_id=scope.tenant_id,
                    audit_id=audit.id,
                    kind="token_budget_alert",
                    project_id=scope.project_id,
                    workflow_id=None,
                    ref_ids=(),
                    extra={
                        "key": key,
                        "level": level,
                        "scope_kind": scope_kind,
                        "used": used,
                        "cap": cap,
                        "percent": percent,
                    },
                )
            else:
                notify_project(
                    session,
                    scope.tenant_id,
                    type=type,
                    project_id=scope.project_id,
                    source=Source("token-budget", key),
                    params=params,
                )
            session.commit()
