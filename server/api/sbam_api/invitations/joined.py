# ruff: noqa: E501
"""Invitation admin writers on the joined customer command (create, resend, revoke). Mounted only when
`app.state.joined_commands` is set; `required` mode never falls back. The invitation email is a queued
outbox row committed with the change; the worker relay sends it AFTER commit (no provider effect under
authority locks)."""

import uuid

from sbam_contracts.invitations import InvitationCreate
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.email_policy import service as email_policy
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.invitations import service
from sbam_api.invitations.config import InvitationConfig


def create_via_runtime(
    runtime: JoinedCommandRuntime,
    actor: CurrentUser,
    body: InvitationCreate,
    config: InvitationConfig,
    key: str | None,
    *,
    membership: bool = False,
    require_admin_approval: bool = False,
) -> uuid.UUID:
    def business(session: Session) -> uuid.UUID:
        return service.apply_create(
            session,
            actor,
            body,
            config,
            membership=membership,
            require_admin_approval=require_admin_approval,
            policy_check=email_policy.routed_check_invite,
        ).id

    return run_joined(
        runtime,
        actor,
        business,
        command="invitation_membership_create" if membership else "invitation_create",
        payload=[body.email.lower(), sorted(map(str, body.roles)), membership],
        key=key,
    )


def resend_via_runtime(
    runtime: JoinedCommandRuntime,
    actor: CurrentUser,
    invitation_id: uuid.UUID,
    if_match: str | None,
    config: InvitationConfig,
    key: str | None,
) -> uuid.UUID:
    def business(session: Session) -> tuple[uuid.UUID, bool]:
        row, expired = service.apply_resend(
            session,
            actor,
            invitation_id,
            if_match,
            config,
            policy_check=email_policy.routed_check_invite,
        )
        return row.id, expired

    invitation, expired = run_joined(
        runtime,
        actor,
        business,
        command="invitation_resend",
        payload=[str(invitation_id), if_match],
        key=key,
    )
    if expired:  # the expiry committed with the journal; only now the refusal is raised
        raise service._conflict("This invitation has expired. Create a new one.")
    return invitation


def revoke_via_runtime(
    runtime: JoinedCommandRuntime,
    actor: CurrentUser,
    invitation_id: uuid.UUID,
    if_match: str | None,
    key: str | None,
) -> uuid.UUID:
    def business(session: Session) -> uuid.UUID:
        return service.apply_revoke(session, actor, invitation_id, if_match).id

    return run_joined(
        runtime,
        actor,
        business,
        command="invitation_revoke",
        payload=[str(invitation_id), if_match],
        key=key,
    )
