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
from sbam_api.core.conventions import ApiError, guard_privileged_grant, not_found
from sbam_api.core.joined_command import run_joined
from sbam_api.core.workspace import Workspace
from sbam_api.email_policy import service as email_policy
from sbam_api.identity import repository, service
from sbam_api.identity.idp_sync import converge_user
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.keycloak_admin import MAIL_FAILED_TITLE, user_exists
from sbam_api.identity.models import Tenant, User

INVITE_OUTCOMES = (
    "USER_INVITED",
    "USER_INVITE_SKIPPED",
    "USER_INVITE_FAILED",
    "USER_INVITE_RECONCILED",
)


def _invite_audit(
    session: Session, actor: CurrentUser, action: str, operation_id: str, after: dict[str, object]
) -> None:
    from sbam_api.audit.repository import record
    from sbam_api.core.logging import correlation_id_var

    record(
        session,
        tenant_id=actor.tenant_id,
        actor_id=str(actor.user_id),
        action=action,
        entity_type="user_invite",
        entity_id=operation_id,
        before=None,
        after={"operation_id": operation_id, **after},
        correlation_id=correlation_id_var.get() or "unknown",
    )


def invite_via_runtime(
    runtime: JoinedCommandRuntime,
    route_session: Session,
    users: UserAdmin,
    actor: CurrentUser,
    body: UserInvite,
    key: str | None,
    *,
    require_admin_approval: bool = False,
) -> User:
    """AUTHORIZE + RECORD INTENT -> PROVIDER EFFECT -> RECORD RESULT (commit-first adapted to an
    external create: Keycloak ignores an explicit user id and `users.id` IS the Keycloak sub, so the
    user row cannot be committed before the account exists).

    1. `user_invite_request` (joined command): the FULL authorization (assurance acr 2 with the
       RFC 9470 step-up 401, session, binding, lease), the in-tenant conflict check, one
       `USER_INVITE_REQUESTED` audit carrying a server operation id. NO Keycloak call has happened:
       a refused authorization stops here with nothing external.
    2. The provider account is created OUTSIDE any lock, tagged with the operation id and the tenant
       (the realm's reviewed provisioning marker attributes).
    3. `user_invite` (joined command): the users row + `USER_INVITED` carrying the same operation id.
    Both commands are keyed `<key>:request` / `<key>:commit`. A definite step-2 failure writes
    `USER_INVITE_FAILED` so the reconciliation sweep (`idp_sync.reconcile_invites`) never touches it;
    an ambiguous one (the provider may or may not have created the account) is left for the sweep,
    which only ever deletes an account it can PROVE belongs to this intent. The sweep never
    re-drives the effect: the admin re-invites."""
    tenant = route_session.get(Tenant, actor.tenant_id)
    if tenant is None:
        raise not_found()
    if repository.email_in_tenant(route_session, tenant.id, body.email):
        raise user_exists()
    roles = sorted(map(str, body.roles))
    guard_privileged_grant(roles, enabled=require_admin_approval)  # SF-13
    tenant_id, org_id = tenant.id, tenant.keycloak_org_id
    route_session.rollback()  # no connection held across the provider call
    operation = key or "op-" + uuid.uuid4().hex
    operation_id = str(uuid.uuid4())

    def request(session: Session) -> None:
        if repository.email_in_tenant(session, tenant_id, body.email):
            raise user_exists()
        email_policy.routed_check_invite(
            session, body.email
        )  # tenant email-domain policy, before any provider effect
        _invite_audit(
            session,
            actor,
            "USER_INVITE_REQUESTED",
            operation_id,
            {"email": body.email, "roles": roles},
        )

    run_joined(
        runtime, actor, request,
        command="user_invite_request", payload=[body.email, roles], key=operation[:100] + ":request",
    )  # fmt: skip

    def close(action: str, reason: str) -> None:
        """Best-effort outcome for a definite failure: the intent is closed so the sweep leaves it alone."""

        def business(session: Session) -> None:
            _invite_audit(
                session, actor, action, operation_id, {"email": body.email, "reason": reason}
            )

        try:
            run_joined(
                runtime, actor, business,
                command="user_invite_close", payload=[operation_id, action], key=operation[:90] + ":" + action.lower(),
            )  # fmt: skip
        except ApiError:
            pass  # the sweep closes it

    provider = getattr(users, "invite_owned", None)
    try:
        if provider is not None:
            kc_id = provider(tenant_id, org_id, body.email, roles, operation_id)
        else:
            kc_id = users.invite(tenant_id, org_id, body.email, roles)
    except ApiError as exc:
        if (
            exc.code == ErrorCode.USER_EXISTS
        ):  # `_skipped_invite` audits USER_INVITE_SKIPPED with the operation id
            return service._skipped_invite(route_session, actor, body, roles, operation_id)
        if (
            getattr(exc, "title", None) == MAIL_FAILED_TITLE
        ):  # the provider deleted its own half-made account
            close("USER_INVITE_FAILED", "invite email not sent")
        raise

    def commit(session: Session) -> uuid.UUID:
        return service.add_invited_user(session, actor, kc_id, body.email, roles, operation_id).id

    try:
        new_id = run_joined(
            runtime, actor, commit,
            command="user_invite", payload=[body.email, roles, kc_id], key=operation[:100] + ":commit",
        )  # fmt: skip
    except ApiError as exc:
        if getattr(exc, "commit_state", "unknown") == "no":
            users.delete(kc_id)
            close("USER_INVITE_FAILED", "user row not committed")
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
    require_admin_approval: bool = False,
) -> User:
    def business(session: Session) -> tuple[uuid.UUID, str, bool]:
        row, changed = service.apply_update_user(
            session,
            actor,
            user_id,
            body,
            if_match,
            revoke_sessions=revoke_sessions,
            require_admin_approval=require_admin_approval,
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
