# ruff: noqa: E501
"""Identity writers on the joined customer command: invite and user update (not mounted unless
`app.state.joined_commands` is set; `required` mode never falls back).

Provider (Keycloak) effects never run under authority locks. INVITE: the provider account is created
first (as the legacy path does), then ONE joined command writes the user row + audit. Compensation: if
the command definitely did NOT commit, the provider account is deleted; if the commit state is unknown
or the security journal committed a refusal, the account is kept for reconciliation (an orphan
INVITED account is safe; deleting an account whose row may exist is not). UPDATE: the change, its audit
and the central session retirement commit together; the cache invalidation and the account-wide
provider convergence run only AFTER the commit."""

import uuid
from collections.abc import Callable, Sequence

from sbam_contracts.api import ErrorCode
from sbam_contracts.identity import UserInvite, UserPatch
from sqlalchemy.orm import Session, sessionmaker

from sbam_api.core.auth import CurrentUser, UserAdmin
from sbam_api.core.conventions import ApiError, not_found
from sbam_api.core.joined_command import run_joined
from sbam_api.core.workspace import Workspace
from sbam_api.identity import repository, service
from sbam_api.identity.idp_sync import converge_user
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.keycloak_admin import user_exists
from sbam_api.identity.models import Tenant, User


def invite_via_runtime(
    runtime: JoinedCommandRuntime,
    route_session: Session,
    users: UserAdmin,
    actor: CurrentUser,
    body: UserInvite,
    key: str | None,
) -> User:
    tenant = route_session.get(Tenant, actor.tenant_id)
    if tenant is None:
        raise not_found()
    if repository.email_in_tenant(route_session, tenant.id, body.email):
        raise user_exists()
    roles = sorted(map(str, body.roles))
    tenant_id, org_id = tenant.id, tenant.keycloak_org_id
    route_session.rollback()  # no connection held across the provider call
    try:
        kc_id = users.invite(tenant_id, org_id, body.email, roles)
    except ApiError as exc:
        if exc.code != ErrorCode.USER_EXISTS:
            raise
        return service._skipped_invite(route_session, actor, body, roles)

    def business(session: Session) -> uuid.UUID:
        return service.add_invited_user(session, actor, kc_id, body.email, roles).id

    try:
        new_id = run_joined(
            runtime,
            actor,
            business,
            command="user_invite",
            payload=[body.email, roles, kc_id],
            key=key,
        )
    except ApiError as exc:
        if getattr(exc, "commit_state", "unknown") == "no":
            users.delete(kc_id)
        raise
    row = route_session.get(User, new_id)
    if row is None:
        raise not_found()
    return row


def update_via_runtime(
    runtime: JoinedCommandRuntime,
    route_session: Session,
    users: UserAdmin,
    actor: CurrentUser,
    user_id: uuid.UUID,
    body: UserPatch,
    if_match: str | None,
    key: str | None,
    *,
    invalidate: Callable[[str], None] | None,
    revoke_sessions: Callable[..., int] | None,
    memberships: Callable[[str], Sequence[Workspace]] | None,
) -> User:
    def business(session: Session) -> tuple[uuid.UUID, str, bool]:
        row, changed = service.apply_update_user(
            session, actor, user_id, body, if_match, revoke_sessions=revoke_sessions
        )
        return row.id, row.keycloak_sub, changed

    uid, sub, changed = run_joined(
        runtime,
        actor,
        business,
        command="user_update",
        payload=[str(user_id), body.model_dump(mode="json", exclude_unset=True), if_match],
        key=key,
    )
    if changed:  # committed: only now the cache and the provider are touched
        if invalidate is not None:
            invalidate(sub)
        converge_user(
            sessionmaker(bind=route_session.get_bind()), users, uid, memberships=memberships
        )
    row = route_session.get(User, uid)
    if row is None:
        raise not_found()
    route_session.refresh(row)
    return row
