# ruff: noqa: E501
"""Create the operation-owned provisioning operation for each ACCEPTED FDE invitation (ADR 0050).

Anonymous accept is database-only and stays frozen (`bam_platform.accept_invitation_v1`). A worker
calls `discover` for one tenant: every ACCEPTED, non-membership, FDE-only invitation that has no
operation yet gets exactly one `identity_provisioning_operations` row in state PENDING, owned by a
deterministic marker. The unique (source_kind, source_id) and marker indexes make the insert
one-winner under concurrent discoverers, so a repeat or a race creates nothing new. No remote I/O
happens here; `invitation_provisioning.step` drives the operation afterwards.

An invitation is skipped, never repaired, when its address already has a membership row in the
tenant (the legacy invite already made the account) or its creator is not a plain user id (the
executor would refuse it). Refusals are the executor's job: this only creates intent.
"""

import uuid
from uuid import UUID

from sbam_contracts.invitations import InvitationCreate
from sqlalchemy import (
    exists,
    func,
    select,  # noqa: TID251 - tenant-pinned discovery query, scoped below
)
from sqlalchemy.exc import IntegrityError

from sbam_api.audit.repository import record
from sbam_api.db.repository import TenantContext
from sbam_api.identity.approval_invitation import invitation_id_for as approval_invitation_id
from sbam_api.identity.models import User
from sbam_api.identity.provisioning_mirror_repository import SessionFactory
from sbam_api.identity.provisioning_models import ProvisioningOperation
from sbam_api.identity.provisioning_repository import ProvisioningRepository
from sbam_api.invitations.models import Invitation

BATCH = 50
_NAMESPACE = uuid.UUID("5f0c4d6e-3b21-4a58-9c0e-1d7a6e4b9f10")


def marker_for(invitation_id: UUID) -> UUID:
    """The operation's ownership marker is a pure function of its source: a retry or a second
    discoverer derives the same value, so the provider account can be proven to belong to it."""
    return uuid.uuid5(_NAMESPACE, f"invitation:{invitation_id}")


def _plain_user_id(value: str | None) -> bool:
    try:
        return value is not None and str(UUID(value)) == value
    except ValueError:
        return False


def discover(
    sessions: SessionFactory,
    ctx: TenantContext,
    *,
    limit: int = BATCH,
) -> int:
    """Create at most `limit` missing operations for this tenant; returns how many were made."""
    if not 0 < limit <= BATCH:
        raise ValueError("bounded batch required")
    made = 0
    with sessions() as session:
        repo = ProvisioningRepository(session, ctx)
        has_op = exists().where(
            ProvisioningOperation.source_kind == "INVITATION",
            ProvisioningOperation.source_id == Invitation.id,
        )
        has_user = exists().where(
            User.tenant_id == Invitation.tenant_id,
            func.lower(User.email) == func.lower(Invitation.email),
        )
        candidates = session.scalars(
            select(Invitation)
            .where(
                Invitation.tenant_id == ctx.tenant_id,
                Invitation.state == "ACCEPTED",
                Invitation.membership.is_(False),
                Invitation.deleted_at.is_(None),
                Invitation.accepted_at.is_not(None),
                ~has_op,
                ~has_user,
            )
            .order_by(Invitation.accepted_at, Invitation.id)
            .limit(limit)
        ).all()
        for invitation in candidates:
            if invitation.roles != ["sbam-fde"] or not _plain_user_id(invitation.created_by):
                continue
            try:
                with session.begin_nested():
                    operation = repo.add(
                        ProvisioningOperation(
                            tenant_id=ctx.tenant_id,
                            source_kind="INVITATION",
                            source_id=invitation.id,
                            request_snapshot=InvitationCreate(
                                email=invitation.email, roles=["sbam-fde"]
                            ).model_dump(mode="json"),
                            ownership_marker=marker_for(invitation.id),
                            state="PENDING",
                            checkpoint="PENDING",
                            created_by=invitation.created_by,
                        )
                    )
                    record(
                        session,
                        tenant_id=ctx.tenant_id,
                        actor_id="system",
                        action="PROVISIONING_REQUESTED",
                        entity_type="identity_provisioning",
                        entity_id=str(operation.id),
                        correlation_id=f"provisioning:{operation.id}",
                        after={"source": "INVITATION", "source_id": str(invitation.id)},
                    )
            except IntegrityError:
                continue  # a concurrent discoverer won this source: exactly one operation exists
            made += 1
        session.commit()
    return made


def discover_approvals(sessions: SessionFactory, ctx: TenantContext, *, limit: int = BATCH) -> int:
    """Release confirmed-approval operations to the executor: AWAITING_ACCEPTANCE -> PENDING.

    A PROMOTE has nothing to wait for. A CREATE waits for the target's OWN mailbox-proof invitation (the one whose id is
    a function of the approval) to be ACCEPTED. This decides nothing about authority: the provisioning routines
    re-check the consumed approval, the initiating admin and the tenant on every call, so a wrong release here can only
    be refused there."""
    if not 0 < limit <= BATCH:
        raise ValueError("bounded batch required")
    released = 0
    with sessions() as session:
        rows = session.scalars(
            select(ProvisioningOperation)
            .where(
                ProvisioningOperation.tenant_id == ctx.tenant_id,
                ProvisioningOperation.source_kind == "APPROVAL",
                ProvisioningOperation.state == "AWAITING_ACCEPTANCE",
                ProvisioningOperation.deleted_at.is_(None),
            )
            .order_by(ProvisioningOperation.created_at, ProvisioningOperation.id)
            .limit(limit)
        ).all()
        for row in rows:
            purpose = (row.request_snapshot or {}).get("purpose")
            if purpose == "CREATE":
                invitation = session.get(Invitation, approval_invitation_id(row.source_id))
                if (
                    invitation is None
                    or invitation.tenant_id != ctx.tenant_id
                    or invitation.state != "ACCEPTED"
                    or invitation.accepted_at is None
                    or invitation.membership
                ):
                    continue
            elif purpose != "PROMOTE":
                continue
            row.state = row.checkpoint = "PENDING"
            released += 1
        session.commit()
    return released
