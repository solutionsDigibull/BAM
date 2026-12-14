# ruff: noqa: E501
"""Privileged-account approval for a TENANT admin: intent and confirm (ADR 0050, #1339).

DESIGN CANDIDATE for review; not wired to any route, worker or email kind. `apply_*`-style: both
functions run inside the caller's single transaction (a joined command) and never commit, roll back or
perform remote I/O. Outcomes are RETURNED, never raised, because a refused code attempt must be
committed (it charges the intent's attempt budget); the route turns an outcome into 404/409 afterwards.

* `request_intent`: re-validates the actor's CURRENT grant, enforces idempotency and a per-actor cap of
  live intents, issues a six-digit code, stores only its keyed digest (never the code), queues the code to
  the actor's own verified mailbox through the durable email outbox (`send` callback) and audits the intent.
  The audit and the row never contain the code.
* `confirm`: takes the tenant row, then the approval row under FOR UPDATE; the actor, session and mailbox
  must be those that asked (else None: conceal). It re-validates the actor's CURRENT grant under the lock
  (a revocation between intent and confirm refuses and consumes nothing), verifies the digest in constant
  time, persists the decision (attempts / LOCKED / EXPIRED / CONSUMED, never an account lock) and, on
  CONSUMED only, inserts the unique durable provisioning operation (source APPROVAL, one per approval) with
  its audit row in the same transaction. The operation starts AWAITING_ACCEPTANCE: no executor consumes an
  APPROVAL source yet, and a new target must still accept its own invitation.
Super-admin targets are NOT handled here (operator channel, migration 0108 pattern)."""

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from pydantic import SecretStr
from sbam_contracts.account_approval import ApprovalState, PrivilegedAccountIntent
from sqlalchemy import (
    func,
    select,  # noqa: TID251 - tenant-pinned; scoped by explicit tenant_id below
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.db.repository import TenantContext
from sbam_api.email_policy import service as email_policy
from sbam_api.identity.approval_invitation import create_target_invitation
from sbam_api.identity.approval_models import AccountApproval
from sbam_api.identity.approval_otp import (
    ApprovalBinding,
    ApprovalDecision,
    ApprovalKeyring,
    issue_versioned,
    verify_versioned,
)
from sbam_api.identity.approval_repository import ApprovalRepository
from sbam_api.identity.models import Tenant, User
from sbam_api.identity.provisioning_models import ProvisioningOperation
from sbam_api.identity.provisioning_repository import ProvisioningRepository
from sbam_api.invitations.config import InvitationConfig

MAX_LIVE_INTENTS = 3
BUDGET_WINDOW = timedelta(hours=1)
MAX_INTENTS_PER_WINDOW = 6  # intents an actor may start per window, however they ended
MAX_FAILURES_PER_WINDOW = 9  # wrong codes an actor may spend per window across ALL their intents
_NAMESPACE = uuid.UUID("0d5e7a52-6a0e-4c0e-8d52-7f3c3a1e9b44")


@dataclass(frozen=True)
class ApprovalActor:
    """Server-derived (verified token + session), never request input."""

    user_id: uuid.UUID
    keycloak_sub: str
    session_id: str
    verified_email: str
    tenant_id: uuid.UUID


class Outcome(StrEnum):
    ISSUED = "ISSUED"
    REPLAY = "REPLAY"  # the same idempotent request: the existing intent, no new code
    REFUSED = (
        "REFUSED"  # actor lacks the current grant, or the intent is outside this actor's scope
    )
    CONFLICT = (
        "CONFLICT"  # the idempotency key was used for a different request, or too many live intents
    )
    THROTTLED = "THROTTLED"  # the actor's durable per-window budget is spent: no code is compared or charged
    CONSUMED = "CONSUMED"
    REJECTED = "REJECTED"  # wrong code: attempt charged
    LOCKED = "LOCKED"
    EXPIRED = "EXPIRED"
    CONCEALED = "CONCEALED"  # unknown intent or not the actor/session/mailbox that asked: 404


@dataclass(frozen=True)
class Result:
    outcome: Outcome
    approval_id: uuid.UUID | None = None
    operation_id: uuid.UUID | None = None


PolicyCheck = Callable[[Session, str], bool]


def _policy_admits(
    session: Session, actor: ApprovalActor, email: str, policy_ok: PolicyCheck | None
) -> bool:
    """Tenant email-domain policy for the target address. The joined router passes the routed routine check;
    the direct default reads the tables under the shared policy lock. Never raises into an admit."""
    if policy_ok is not None:
        return policy_ok(session, email)
    return email_policy.activation_allowed(session, actor.tenant_id, email)


def _grant_is_current(session: Session, actor: ApprovalActor) -> bool:
    """Tenant ACTIVE and the actor's own membership ACTIVE with the admin role, read under the caller's locks."""
    tenant = session.get(Tenant, actor.tenant_id)
    user = session.get(User, actor.user_id)
    return bool(
        tenant is not None
        and tenant.status == "ACTIVE"
        and user is not None
        and user.tenant_id == actor.tenant_id
        and user.keycloak_sub == actor.keycloak_sub
        and user.status == "ACTIVE"
        and user.deleted_at is None
        and "sbam-admin" in user.portal_roles
    )


def _utc(value: datetime) -> datetime:
    """A stored instant is UTC; SQLite (tests) hands it back naive, PostgreSQL aware."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _spent(session: Session, actor: ApprovalActor, now: datetime) -> tuple[int, int]:
    """(intents started, wrong codes spent) by this actor in the window, read from the durable intent rows.

    The window is measured on each intent's `expires_at` (issue time + TTL), so it follows the injected clock
    and survives restarts and every instance. The caller already holds the tenant row lock, so two requests
    of one actor cannot both read the budget as unspent and then both spend it."""
    started, failed = session.execute(
        select(func.count(), func.coalesce(func.sum(AccountApproval.attempts), 0)).where(
            AccountApproval.tenant_id == actor.tenant_id,
            AccountApproval.actor_id == actor.user_id,
            AccountApproval.expires_at > now - BUDGET_WINDOW,
        )
    ).one()
    return int(started), int(failed)


def _fingerprint(actor: ApprovalActor, intent: PrivilegedAccountIntent) -> str:
    body = json.dumps(
        [actor.keycloak_sub, actor.session_id, intent.model_dump(mode="json")],
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(body.encode()).hexdigest()


def request_intent(
    session: Session,
    actor: ApprovalActor,
    intent: PrivilegedAccountIntent,
    keyring: ApprovalKeyring,
    now: datetime,
    *,
    idempotency_key: str,
    send: Callable[[uuid.UUID, str, SecretStr, datetime], None],
    policy_ok: PolicyCheck | None = None,
) -> Result:
    if intent.tenant_id != actor.tenant_id or intent.target_role != "sbam-admin":
        return Result(Outcome.REFUSED)  # super-admin / other-tenant targets are not this channel
    session.get(Tenant, actor.tenant_id, with_for_update=True)  # tenant first (lock order)
    if not _grant_is_current(session, actor):
        return Result(Outcome.REFUSED)
    if not _policy_admits(session, actor, intent.target_email, policy_ok):
        return Result(Outcome.REFUSED)  # tenant email-domain policy: no approval is issued for it
    ctx = TenantContext(actor.tenant_id)
    repo = ApprovalRepository(session, ctx)
    fingerprint = _fingerprint(actor, intent)
    prior = session.scalars(
        select(AccountApproval).where(
            AccountApproval.tenant_id == actor.tenant_id,
            AccountApproval.actor_id == actor.user_id,
            AccountApproval.session_id == actor.session_id,
            AccountApproval.idempotency_key == idempotency_key,
        )
    ).one_or_none()
    if prior is not None:
        same = prior.request_fingerprint == fingerprint
        return Result(Outcome.REPLAY if same else Outcome.CONFLICT, prior.id)
    live = session.scalar(
        select(func.count())
        .select_from(AccountApproval)
        .where(
            AccountApproval.tenant_id == actor.tenant_id,
            AccountApproval.actor_id == actor.user_id,
            AccountApproval.state == ApprovalState.PENDING.value,
            AccountApproval.expires_at > now,
        )
    )
    if (live or 0) >= MAX_LIVE_INTENTS:
        return Result(Outcome.CONFLICT)
    started, failed = _spent(session, actor, now)
    if started >= MAX_INTENTS_PER_WINDOW or failed >= MAX_FAILURES_PER_WINDOW:
        return Result(Outcome.THROTTLED)
    approval_id = uuid.uuid4()
    issued = issue_versioned(
        keyring,
        approval_id,
        actor.keycloak_sub,
        actor.session_id,
        intent,
        now,
        approval_email=actor.verified_email,
    )
    row = repo.add(
        AccountApproval(
            id=approval_id,
            tenant_id=actor.tenant_id,
            actor_id=actor.user_id,
            actor_sub=actor.keycloak_sub,
            session_id=actor.session_id,
            approval_email=issued.issued.binding.approval_email,
            request_snapshot=intent.model_dump(mode="json"),
            code_digest=issued.issued.digest.hex(),
            key_version=issued.key_version,
            expires_at=issued.issued.binding.expires_at,
            state=ApprovalState.PENDING.value,
            attempts=0,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
    )
    send(
        row.id, row.approval_email, issued.issued.code, row.expires_at
    )  # queued in THIS transaction
    record(
        session,
        tenant_id=actor.tenant_id,
        actor_id=str(actor.user_id),
        action="ACCOUNT_APPROVAL_REQUESTED",
        entity_type="account_approval",
        entity_id=str(row.id),
        correlation_id=f"approval:{row.id}",
        after={"purpose": intent.purpose, "target_role": intent.target_role},
    )
    return Result(Outcome.ISSUED, row.id)


def confirm(
    session: Session,
    actor: ApprovalActor,
    approval_id: uuid.UUID,
    code: SecretStr,
    keyring: ApprovalKeyring,
    now: datetime,
    invitation_config: InvitationConfig | None = None,
    policy_ok: PolicyCheck | None = None,
) -> Result:
    session.get(Tenant, actor.tenant_id, with_for_update=True)  # tenant, then the approval row
    row = ApprovalRepository(session, TenantContext(actor.tenant_id)).locked(
        approval_id, actor.user_id, actor.session_id
    )
    if row is None:
        return Result(Outcome.CONCEALED)
    if not _grant_is_current(session, actor):
        return Result(
            Outcome.REFUSED, row.id
        )  # revoked since the intent: nothing consumed or charged
    if (
        row.state == ApprovalState.PENDING.value
        and _spent(session, actor, now)[1] >= MAX_FAILURES_PER_WINDOW
    ):
        return Result(
            Outcome.THROTTLED, row.id
        )  # spent budget: compare nothing, charge nothing, consume nothing
    intent = PrivilegedAccountIntent.model_validate(row.request_snapshot)
    if not _policy_admits(session, actor, intent.target_email, policy_ok):
        return Result(
            Outcome.REFUSED, row.id
        )  # policy tightened since the intent: nothing consumed or charged
    binding = ApprovalBinding(
        row.id, row.actor_sub, row.session_id, row.approval_email, intent, _utc(row.expires_at)
    )
    decision = verify_versioned(
        keyring,
        row.key_version,
        binding,
        bytes.fromhex(row.code_digest),
        ApprovalDecision(ApprovalState(row.state), row.attempts),
        actor_sub=actor.keycloak_sub,
        actor_session_id=actor.session_id,
        approval_email=actor.verified_email,
        code=code,
        now=now,
    )
    if decision is None:
        return Result(Outcome.CONCEALED)
    row.state, row.attempts = decision.state.value, decision.attempts
    if not decision.accepted:
        outcome = {
            ApprovalState.PENDING: Outcome.REJECTED,
            ApprovalState.LOCKED: Outcome.LOCKED,
            ApprovalState.EXPIRED: Outcome.EXPIRED,
            ApprovalState.CONSUMED: Outcome.CONSUMED,  # a replay of a consumed intent
        }[decision.state]
        if decision.state is not ApprovalState.CONSUMED:
            record(
                session,
                tenant_id=actor.tenant_id,
                actor_id=str(actor.user_id),
                action="ACCOUNT_APPROVAL_" + outcome.value,
                entity_type="account_approval",
                entity_id=str(row.id),
                correlation_id=f"approval:{row.id}",
                after={"attempts": row.attempts},
            )
        return Result(outcome, row.id)
    try:
        with session.begin_nested():
            operation = ProvisioningRepository(session, TenantContext(actor.tenant_id)).add(
                ProvisioningOperation(
                    tenant_id=actor.tenant_id,
                    source_kind="APPROVAL",
                    source_id=row.id,
                    request_snapshot=intent.model_dump(mode="json"),
                    ownership_marker=uuid.uuid5(_NAMESPACE, f"approval:{row.id}"),
                    state="AWAITING_ACCEPTANCE",
                    checkpoint="AWAITING_ACCEPTANCE",
                    created_by=str(actor.user_id),
                )
            )
    except (
        IntegrityError
    ):  # cannot happen under the row lock; fail closed rather than double-create
        row.state = ApprovalState.PENDING.value
        return Result(Outcome.CONFLICT, row.id)
    if intent.purpose == "CREATE" and intent.target_role == "sbam-admin":
        # the target proves THEIR mailbox through their own invitation; it grants nothing (see approval_invitation)
        create_target_invitation(
            session,
            TenantContext(actor.tenant_id),
            approval_id=row.id,
            initiator_id=actor.user_id,
            initiator_sub=actor.keycloak_sub,
            target_email=intent.target_email,
            config=invitation_config or InvitationConfig(),
        )
    record(
        session,
        tenant_id=actor.tenant_id,
        actor_id=str(actor.user_id),
        action="ACCOUNT_APPROVAL_CONSUMED",
        entity_type="account_approval",
        entity_id=str(row.id),
        correlation_id=f"approval:{row.id}",
        after={"operation_id": str(operation.id)},
    )
    return Result(Outcome.CONSUMED, row.id, operation.id)
