"""Identity API: the caller's own profile (E2.3) and tenant users (E2.4).

There is no tenant API (`/admin/tenants` was removed, #1235): tenants are created, suspended and
reactivated by the platform operator tool (`identity/tenant_cli.py`, ADR 0049), not from a portal.
`/admin/users` and `/admin/audit` are the caller's tenant only (another tenant's user: 404).
`/me` answers for any signed-in user.
"""

import uuid
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel
from sbam_contracts.api import ErrorCode, Page
from sbam_contracts.audit import AuditEntry
from sbam_contracts.identity import (
    Me,
    TenantUser,
    UserInvite,
    UserPatch,
    UserProfile,
    UserStatus,
)
from sbam_contracts.identity import Tenant as TenantOut
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from sbam_api.core.auth import Auth, CurrentUser, admin, authenticated
from sbam_api.core.conventions import ApiError, etag
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.request_session import request_scoped
from sbam_api.core.settings import admin_approval_required
from sbam_api.db.session import app_sessions
from sbam_api.identity import repository, service
from sbam_api.identity.models import Tenant, User
from sbam_api.identity.session_info import SessionInfo

router = APIRouter(tags=["identity"])

Admin = Annotated[CurrentUser, Depends(admin)]


def db(request: Request) -> Iterator[Session]:
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]


def db_if_tenant(
    request: Request, user: Annotated[CurrentUser, Depends(authenticated)]
) -> Iterator[Session | None]:
    """A session only when the account has a selected tenant. An account with several workspaces and
    none selected has no tenant: `/me` answers from the verified token alone (under fixed-LOGIN routing a
    tenant-less request must not open a tenant principal, which would fail closed as a 503)."""
    if user.tenant_id is None:
        yield None
        return
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


OptionalDb = Annotated[Session | None, Depends(db_if_tenant)]


def _auth(request: Request) -> Auth:
    auth: Auth = request.app.state.auth
    return auth


def _out(tenant: Tenant) -> TenantOut:
    return TenantOut.model_validate(tenant, from_attributes=True)


def tenant_user(row: User, response: Response | None = None) -> TenantUser:
    if response is not None:
        response.headers["ETag"] = etag(row.row_version)
    return TenantUser.model_validate(row, from_attributes=True)


@router.get("/admin/users")
def list_users(
    user: Admin,
    session: Db,
    request: Request,
    limit: str | None = None,
    cursor: str | None = None,
    role: str | None = None,
    active: str | None = None,
) -> Page[TenantUser]:
    """`?limit=1..100 (25)&cursor=&role=sbam-admin|sbam-fde&active=true|false`."""
    secret = request.app.state.settings.cursor_secret.get_secret_value().encode()
    rows, next_cursor = service.list_users(
        session, user, secret, limit=limit, cursor=cursor, role=role, active=active
    )
    return Page[TenantUser](items=[tenant_user(u) for u in rows], next_cursor=next_cursor)


@router.post("/admin/users/invite", status_code=201)
def invite_user(
    body: UserInvite,
    user: Admin,
    session: Db,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> TenantUser:
    if request.app.state.settings.db_routing == "on":
        # Under routing the ONLY invitation lifecycle is the durable one (invitation -> discovery -> provisioning ->
        # server-side activation -> first sign-in), exactly like `/admin/invitations`: a directly created INVITED row
        # would be refused at central admission forever. The legacy direct-Keycloak invite below is dev-only.
        return _invite_via_lifecycle(body, user, session, request, response, idempotency_key)
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.identity import joined  # lazy: import cycle

        row = joined.invite_via_runtime(
            runtime,
            session,
            _auth(request).users,
            user,
            body,
            idempotency_key,
            require_admin_approval=admin_approval_required(request.app.state.settings),
        )
        return tenant_user(row, response)
    row = service.invite_user(
        session,
        _auth(request).users,
        user,
        body,
        require_admin_approval=admin_approval_required(request.app.state.settings),
    )
    return tenant_user(row, response)


def _invite_via_lifecycle(
    body: UserInvite,
    user: CurrentUser,
    session: Session,
    request: Request,
    response: Response,
    idempotency_key: str | None,
) -> TenantUser:
    """`/admin/users/invite` under routing: create the invitation through the joined invitation command (SF-13 guard,
    audit, outbox mail with the accept link) and answer in the TenantUser shape. The person has no `users` row until the
    provisioning executor activates them, so `id` is the INVITATION's id and `status` is INVITED."""
    from sbam_contracts.invitations import InvitationCreate

    from sbam_api.core.conventions import ApiError
    from sbam_api.invitations import joined as invitation_joined
    from sbam_api.invitations import service as invitation_service
    from sbam_api.invitations.router import _config

    runtime = runtime_for(request.app.state)
    if runtime is None:  # fail closed: routing is on, the legacy path must not run
        raise ApiError(503, ErrorCode.SERVICE_UNAVAILABLE, "Customer commands are unavailable.")
    made = invitation_joined.create_via_runtime(
        runtime,
        user,
        InvitationCreate(email=body.email, roles=body.roles),
        _config(request),
        idempotency_key,
        require_admin_approval=admin_approval_required(request.app.state.settings),
    )
    invitation = invitation_service.get(session, user, made)
    response.headers["ETag"] = etag(invitation.row_version)
    return TenantUser(
        id=invitation.id,
        email=invitation.email,
        display_name=None,
        portal_roles=list(invitation.roles),
        status=UserStatus.INVITED,
        last_login_at=None,
        created_at=invitation.created_at,
        row_version=invitation.row_version,
    )


@router.patch("/admin/users/{user_id}")
def patch_user(
    user_id: uuid.UUID,
    body: UserPatch,
    user: Admin,
    session: Db,
    request: Request,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> TenantUser:
    auth = _auth(request)
    central = getattr(request.app.state, "session_authority", None)
    retire = (
        (
            lambda s, tenant_id, subject, reason: central.retire_binding(
                s, subject=subject, reason=reason
            )
        )
        if central
        else None
    )
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.identity import joined  # lazy: import cycle

        row = joined.update_via_runtime(
            runtime,
            session,
            auth.users,
            user,
            user_id,
            body,
            if_match,
            idempotency_key,
            invalidate=auth.state_cache.invalidate,
            revoke_sessions=retire,
            memberships=auth.workspaces.memberships,
            require_admin_approval=admin_approval_required(request.app.state.settings),
        )
        return tenant_user(row, response)
    row = service.update_user(
        session,
        auth.users,
        user,
        user_id,
        body,
        if_match,
        invalidate=auth.state_cache.invalidate,
        revoke_sessions=(
            (
                lambda s, tenant_id, subject, reason: central.retire_binding(
                    s, subject=subject, reason=reason
                )
            )
            if central
            else None
        ),
        memberships=auth.workspaces.memberships,
        require_admin_approval=admin_approval_required(request.app.state.settings),
    )
    return tenant_user(row, response)


class UserErase(BaseModel):
    """Permanent removal of a DEACTIVATED member: `confirm` is their email (their name, or id if they have
    neither) typed back."""

    confirm: str
    reason: str


@router.post("/admin/users/{user_id}/erase")
def erase_user(
    user_id: uuid.UUID, body: UserErase, user: Admin, session: Db, request: Request
) -> dict[str, object]:
    """Remove a deactivated member for good (audit R8 erasure: Keycloak account when this was their
    last membership, mirror row scrubbed, invitations and queued mail scrubbed, one audit row).

    Deactivate first; an admin never removes themselves; the typed `confirm` must match. Under
    DB routing the erasure has no reviewed authority routine yet, so it fails closed (501) rather
    than writing around the routed boundary."""
    from sbam_api.core.settings import keycloak_realm_url
    from sbam_api.identity import erasure
    from sbam_api.identity.keycloak_erasure import KeycloakAccounts
    from sbam_api.identity.tenant_admin import TenantAdminError

    if runtime_for(request.app.state) is not None or request.app.state.settings.db_routing == "on":
        raise ApiError(
            501,
            ErrorCode.SERVICE_UNAVAILABLE,
            "Permanent removal is not available on this deployment yet",
            "Deactivate the user instead. Erasure under database routing needs its reviewed authority routine.",
        )
    if user_id == user.user_id:
        raise ApiError(
            409, ErrorCode.CONFLICT, "You can't remove your own account", "Ask another admin."
        )
    target = session.get(User, user_id)
    if target is None or target.tenant_id != user.tenant_id:
        raise ApiError(404, ErrorCode.NOT_FOUND, "No such user")
    expected = (target.email or target.display_name or str(target.id)).strip()
    if not expected or body.confirm.strip() != expected:
        raise ApiError(
            422, ErrorCode.VALIDATION_ERROR, "Type the user's email to confirm the removal"
        )
    target_sub = target.keycloak_sub
    settings = request.app.state.settings
    secret = settings.keycloak_admin_client_secret
    if secret is None:
        raise ApiError(503, ErrorCode.IDP_UNAVAILABLE, "The identity provider is not configured")
    accounts = KeycloakAccounts(
        keycloak_realm_url(settings), settings.keycloak_admin_client_id, secret.get_secret_value()
    )
    try:
        out = erasure.erase_user(
            session,
            accounts,
            tenant_id=user.tenant_id,
            user_id=user_id,
            operator=user.email or str(user.user_id),
            reason=body.reason,
        )
    except TenantAdminError as exc:  # deactivate-first, already erased, bad reason
        raise ApiError(
            409, ErrorCode.INVALID_TRANSITION, "Can't remove this user", str(exc)
        ) from exc
    _auth(request).state_cache.invalidate(target_sub)
    return {
        "removed": True,
        "account_deleted": out.account_deleted,
        "invitations_scrubbed": out.invitations_scrubbed,
        "mail_scrubbed": out.mail_scrubbed,
        "assignments_removed": out.assignments_removed,
    }


@router.get("/admin/audit")
def list_audit(
    user: Admin,
    session: Db,
    request: Request,
    limit: str | None = None,
    cursor: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    actor: str | None = None,
    start: Annotated[str | None, Query(alias="from")] = None,
    end: Annotated[str | None, Query(alias="to")] = None,
) -> Page[AuditEntry]:
    """`?entity_type=&entity_id=&actor=&from=&to=&limit=1..100 (25)&cursor=`, newest first."""
    secret = request.app.state.settings.cursor_secret.get_secret_value().encode()
    rows, next_cursor = service.list_audit(
        session,
        user,
        secret,
        limit=limit,
        cursor=cursor,
        entity_type=entity_type,
        entity_id=entity_id,
        actor_id=actor,
        start=start,
        end=end,
    )
    items = [
        AuditEntry(
            id=r.id,
            action=r.action,
            entity_type=r.entity_type,
            entity_id=r.entity_id,
            actor_id=r.actor_id,
            before=r.before,
            after=r.after,
            correlation_id=r.correlation_id,
            created_at=r.at,
        )
        for r in rows
    ]
    return Page[AuditEntry](items=items, next_cursor=next_cursor)


@router.post("/auth/logout", status_code=204)
def logout(request: Request, user: Annotated[CurrentUser, Depends(authenticated)]) -> Response:
    """The caller's session signed out: its tokens stop working now, not at `exp` (A-32). The
    portal calls this just before the Keycloak end-session redirect. Idempotent; a token without a
    `sid` has nothing to revoke."""
    auth: Auth = request.app.state.auth
    if user.session_id is not None:
        auth.revocations.revoke(user.session_id, user.keycloak_sub)
    auth.sessions.revoke_current(user)  # the server-side lease ends now (M6)
    auth.state_cache.invalidate(user.keycloak_sub)  # A-12: what a logout should drop
    return Response(status_code=204)


@router.post("/auth/logout-all", status_code=204)
def logout_all(request: Request, user: Annotated[CurrentUser, Depends(authenticated)]) -> Response:
    """Sign the account out everywhere: every lease is revoked and tokens minted before now cannot
    start a new one. The portal then ends the Keycloak session as for a normal logout."""
    auth: Auth = request.app.state.auth
    if user.session_id is not None:
        auth.revocations.revoke(user.session_id, user.keycloak_sub)
    auth.sessions.revoke_all(user)
    auth.state_cache.invalidate(user.keycloak_sub)
    return Response(status_code=204)


class AppLeaseOut(BaseModel):
    app_lease_id: str


@router.post("/auth/app-lease")
def app_lease(
    request: Request, user: Annotated[CurrentUser, Depends(authenticated)]
) -> AppLeaseOut:
    """BFF bootstrap: the server-owned lease id of THIS session. Only the BFF stores/forwards it."""
    from sbam_api.identity.request_adapters import CustomerAdapterUnavailableError
    from sbam_api.tenancy.principal_sessions import PrincipalUnavailableError

    runtime = request.app.state.joined_commands
    if runtime is None:
        raise ApiError(404, ErrorCode.NOT_FOUND, "Not found")
    try:
        return AppLeaseOut(app_lease_id=runtime.current_app_lease(user))
    except (SQLAlchemyError, CustomerAdapterUnavailableError, PrincipalUnavailableError):
        raise ApiError(401, ErrorCode.UNAUTHENTICATED, "The session is no longer valid.") from None


@router.get("/auth/session")
def session_state(
    request: Request, user: Annotated[CurrentUser, Depends(authenticated)]
) -> SessionInfo:
    """Server time of expiry for the UI's warning. A read: it never extends the session."""
    return _session_info(request)


@router.post("/auth/session/continue")
def session_continue(
    request: Request, user: Annotated[CurrentUser, Depends(authenticated)]
) -> SessionInfo:
    """The one explicit "stay signed in" call: counted as activity by the session gate."""
    return _session_info(request)


def _session_info(request: Request) -> SessionInfo:
    state = getattr(request.state, "session_state", None)
    if state is None:  # enforcement off, or an account without tenant sessions
        return SessionInfo(
            enforced=False, expires_at=None, idle_expires_at=None, step_up_fresh=False
        )
    return SessionInfo(
        enforced=True,
        expires_at=state.expires_at,
        idle_expires_at=state.idle_expires_at,
        step_up_fresh=state.step_up_fresh,
    )


@router.get("/me")
def me(user: Annotated[CurrentUser, Depends(authenticated)], session: OptionalDb) -> Me:
    # No selected tenant (picker pending, or a platform operator): the token's identity only. The
    # client then asks GET /workspaces (own memberships) and POST /workspaces/select.
    row = (
        repository.user_by_sub(session, user.keycloak_sub, user.tenant_id)
        if session is not None and user.tenant_id
        else None
    )
    tenant = session.get(Tenant, user.tenant_id) if session is not None and user.tenant_id else None
    return Me(
        user=UserProfile.model_validate(row, from_attributes=True) if row else None,
        tenant=_out(tenant) if tenant else None,
        roles=sorted(user.roles & set(service.PORTAL_ROLES)),
        assigned_projects=sorted(user.assigned_project_ids),
    )


# Workspace selection shares the identity prefix; included last so every route above is registered.
from sbam_api.identity.workspace_router import router as _workspace_router  # noqa: E402

router.include_router(_workspace_router)


from sbam_api.identity.approval_router import router as _approval_router  # noqa: E402

router.include_router(_approval_router)

from sbam_api.identity.status_router import router as _status_router  # noqa: E402

router.include_router(_status_router)
