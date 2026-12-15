"""Invitation API (ADR 0048, E-SMTP.3).

`/admin/invitations*` is the caller's tenant only (another tenant's invitation: 404).
`POST /invitations/accept` has no user token: the invitation token is the credential, so it carries
the `internal` policy (the route authenticates the caller itself) and its own per-address budget.
"""

import threading
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated

import anyio.to_thread
from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sbam_contracts.api import ErrorCode
from sbam_contracts.invitations import (
    Invitation as InvitationOut,
)
from sbam_contracts.invitations import (
    InvitationAccept,
    InvitationAccepted,
    InvitationCreate,
    InvitationList,
    InvitationState,
)
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, admin, internal, verified_identity
from sbam_api.core.conventions import ApiError, etag, not_found
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.ratelimit import SlidingWindow
from sbam_api.core.request_session import request_scoped
from sbam_api.core.settings import admin_approval_required
from sbam_api.db.session import app_sessions
from sbam_api.invitations import service, tokens
from sbam_api.invitations.config import InvitationConfig
from sbam_api.invitations.models import Invitation

router = APIRouter(tags=["invitations"])

Admin = Annotated[CurrentUser, Depends(admin)]
_lock = threading.Lock()


def db(request: Request) -> Iterator[Session]:
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]


def _config(request: Request) -> InvitationConfig:
    """Read once per app, from the environment (tests set `app.state.invitation_config`)."""
    with _lock:
        state = request.app.state
        if getattr(state, "invitation_config", None) is None:
            state.invitation_config = InvitationConfig.from_env()
        config: InvitationConfig = state.invitation_config
        return config


def _out(row: Invitation, response: Response | None = None) -> InvitationOut:
    if response is not None:
        response.headers["ETag"] = etag(row.row_version)
    return InvitationOut.model_validate(row, from_attributes=True)


@router.post("/admin/invitations", status_code=201)
def create_invitation(
    body: InvitationCreate,
    user: Admin,
    session: Db,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> InvitationOut:
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.invitations import joined  # lazy: import cycle

        made = joined.create_via_runtime(
            runtime,
            user,
            body,
            _config(request),
            idempotency_key,
            require_admin_approval=admin_approval_required(request.app.state.settings),
        )
        return _out(service.get(session, user, made), response)
    return _out(
        service.create(
            session,
            user,
            body,
            _config(request),
            require_admin_approval=admin_approval_required(request.app.state.settings),
        ),
        response,
    )


@router.get("/admin/invitations")
def list_invitations(user: Admin, session: Db) -> InvitationList:
    return InvitationList(invitations=[_out(r) for r in service.list_all(session, user)])


@router.get("/admin/invitations/{invitation_id}")
def get_invitation(
    invitation_id: uuid.UUID, user: Admin, session: Db, response: Response
) -> InvitationOut:
    return _out(service.get(session, user, invitation_id), response)


@router.post("/admin/invitations/{invitation_id}/resend")
def resend_invitation(
    invitation_id: uuid.UUID,
    user: Admin,
    session: Db,
    request: Request,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> InvitationOut:
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.invitations import joined  # lazy: import cycle

        done = joined.resend_via_runtime(
            runtime, user, invitation_id, if_match, _config(request), idempotency_key
        )
        return _out(service.get(session, user, done), response)
    row = service.resend(session, user, invitation_id, if_match, _config(request))
    return _out(row, response)


@router.post("/admin/invitations/{invitation_id}/revoke")
def revoke_invitation(
    invitation_id: uuid.UUID,
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> InvitationOut:
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.invitations import joined  # lazy: import cycle

        done = joined.revoke_via_runtime(runtime, user, invitation_id, if_match, idempotency_key)
        return _out(service.get(session, user, done), response)
    return _out(service.revoke(session, user, invitation_id, if_match), response)


def _accept_budget(request: Request, config: InvitationConfig) -> None:
    """Attempts per source IP per minute, hits and misses alike. Behind a proxy the source is the
    proxy, so this is one shared bucket: a flood guard, not per-user (the 256-bit token is what
    stops guessing). X-Forwarded-For is not trusted here: a client could spoof it."""
    with _lock:
        window = getattr(request.app.state, "invitation_accept_window", None)
        if window is None:
            window = request.app.state.invitation_accept_window = SlidingWindow(
                config.accept_per_minute
            )
    host = request.client.host if request.client else "unknown"
    wait = window.hit(host, time.monotonic())
    if wait:
        seconds = str(max(1, int(wait + 0.999)))
        raise ApiError(
            429,
            ErrorCode.RATE_LIMITED,
            "Too many requests",
            f"Too many attempts. Try again in {seconds} s.",
            headers={"Retry-After": seconds},
        )


def accept_db(request: Request) -> Iterator[Session | None]:
    """No request session when the platform accept LOGIN serves the token (routing ON: the tenant is
    unknown until the token is looked up, so no tenant principal can be opened for it)."""
    if getattr(request.app.state, "platform_invitations", None) is not None:
        yield None
        return
    yield from db(request)


AcceptDb = Annotated[Session | None, Depends(accept_db)]


def membership_db(request: Request) -> Iterator[Session | None]:
    """No request session when the ACCOUNT authority serves the accept (routing ON): the signed-in
    account may have no selected tenant, so a tenant principal cannot be opened for it (it would
    fail closed as a 503).
    """
    if getattr(request.app.state, "platform_accounts", None) is not None:
        yield None
        return
    yield from db(request)


MembershipDb = Annotated[Session | None, Depends(membership_db)]


@router.post("/invitations/accept", dependencies=[Depends(internal)])
async def accept_invitation(request: Request, session: AcceptDb) -> InvitationAccepted:
    """Single-use. Unknown, expired, consumed, revoked, wrong-tenant and malformed tokens are all
    the same 404 (the body is parsed here, not by FastAPI, so a malformed one is not a 422)."""
    _accept_budget(request, _config(request))
    try:
        body = InvitationAccept.model_validate_json(await request.body())
    except ValidationError:
        raise not_found() from None
    platform = getattr(request.app.state, "platform_invitations", None)
    if (
        platform is not None
    ):  # fixed-LOGIN routing: the token, not a tenant principal, finds the tenant
        hit = await anyio.to_thread.run_sync(
            platform.accept, tokens.hash_token(body.token), datetime.now(UTC)
        )
        if hit is None:
            tokens.matches(body.token, tokens.DUMMY_HASH)  # same work as a hit: no timing oracle
            raise not_found()
        return InvitationAccepted(state=InvitationState.ACCEPTED, continue_url=None)
    if session is None:  # the legacy single-database path needs a session
        raise RuntimeError("invitation accept needs the platform channel or a session")
    await anyio.to_thread.run_sync(service.accept, session, body)
    return InvitationAccepted(state=InvitationState.ACCEPTED, continue_url=None)


# --- existing accounts joining another tenant -----------------------------------------------------


class MembershipAccept(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=20, max_length=200)


class MembershipJoined(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: uuid.UUID
    name: str
    roles: list[str]


Account = Annotated[CurrentUser, Depends(verified_identity)]


@router.post("/admin/memberships/invitations", status_code=201)
def invite_existing_account(
    body: InvitationCreate,
    user: Admin,
    session: Db,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> InvitationOut:
    """Invite an address to join THIS tenant as an existing account. The answer never says whether
    the address has an account: it is the same invitation either way, and the link works only
    for the signed-in account that owns that verified address."""
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.invitations import joined  # lazy: import cycle

        made = joined.create_via_runtime(
            runtime,
            user,
            body,
            _config(request),
            idempotency_key,
            membership=True,
            require_admin_approval=admin_approval_required(request.app.state.settings),
        )
        return _out(service.get(session, user, made), response)
    return _out(
        service.create(
            session,
            user,
            body,
            _config(request),
            membership=True,
            require_admin_approval=admin_approval_required(request.app.state.settings),
        ),
        response,
    )


@router.post("/memberships/accept")
def accept_membership(
    body: MembershipAccept, account: Account, session: MembershipDb, request: Request
) -> MembershipJoined:
    """Single use. The caller is the signed-in account; unknown, expired, consumed, revoked, wrong
    address and unverified email are all the same 404."""
    _accept_budget(request, _config(request))
    accounts = getattr(request.app.state, "platform_accounts", None)
    if accounts is not None:  # routed: the ACCOUNT authority, tenant from the token only
        from sbam_api.db.platform_access import accept_membership

        hit = (
            None
            if not account.session_id
            else accept_membership(
                accounts,
                issuer=request.app.state.auth.sessions.issuer,
                subject=account.keycloak_sub,
                sid=account.session_id,
                token_hash=tokens.hash_token(body.token),
                verified_email=account.email,  # the VERIFIED token email, never the request body
                email_verified=account.email_verified,
                display_name=account.display_name,
            )
        )
        if hit is None:
            tokens.matches(body.token, tokens.DUMMY_HASH)  # no timing oracle
            raise not_found()
        return MembershipJoined(
            tenant_id=hit["tenant_id"], name=hit["tenant_name"], roles=hit["roles"]
        )
    if (
        session is None
    ):  # routing is on but the account authority is not configured: refuse rather than fall back
        raise not_found()
    tenant, roles = service.accept_membership(session, account, body.token)
    return MembershipJoined(tenant_id=tenant.id, name=tenant.name, roles=roles)
