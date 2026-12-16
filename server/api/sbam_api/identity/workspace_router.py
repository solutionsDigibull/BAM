"""Workspace API: list the account's eligible workspaces and select one (server-authorized)."""

import time
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sbam_contracts.api import ErrorCode

from sbam_api.core.auth import (
    PORTAL_ROLE_SET,
    ROLE_ADMIN,
    Auth,
    CurrentUser,
    effective_roles,
    verified_identity,
    wrong_portal,
)
from sbam_api.core.conventions import ApiError, not_found
from sbam_api.core.request_session import bind_request_tenant
from sbam_api.core.settings import Settings
from sbam_api.core.workspace import Workspace, decide
from sbam_api.db.platform_access import PlatformUnavailableError
from sbam_api.identity.assurance import require_assurance

router = APIRouter(prefix="/workspaces", tags=["workspaces"])

Account = Annotated[CurrentUser, Depends(verified_identity)]


class WorkspaceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: uuid.UUID
    name: str
    roles: list[str]


class WorkspaceList(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str  # deny | auto | pick
    workspaces: list[WorkspaceOut]


class SelectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: uuid.UUID


class Selected(BaseModel):
    model_config = ConfigDict(extra="forbid")
    context: str
    expires_in: int
    tenant_id: uuid.UUID
    name: str
    roles: list[str]


FUTURE_SKEW_SECONDS = 5


def _require_recent_authentication(user: CurrentUser, max_age: int) -> None:
    """Entering a privileged workspace needs the account to have authenticated within `max_age`
    seconds (RFC 9470 challenge). Freshness only, from the SIGNED `auth_time`: ADR 0045 declines an
    `acr` requirement, and a missing `auth_time` is never assumed fresh (fail closed)."""
    now = time.time()
    if user.auth_time is not None and -FUTURE_SKEW_SECONDS <= now - user.auth_time <= max_age:
        return
    raise ApiError(
        401,
        ErrorCode.UNAUTHENTICATED,
        "Sign-in verification required",
        headers={
            "WWW-Authenticate": 'Bearer error="insufficient_user_authentication", '
            f'max_age="{max_age}"'
        },
    )


def _auth(request: Request) -> Auth:
    auth: Auth = request.app.state.auth
    return auth


def _signer_or_fail_closed(auth: Auth, settings: Settings):  # type: ignore[no-untyped-def]
    """The workspace signer, or the one correct refusal when there is none.

    `workspace_selection=off` is a deliberate, explicit opt-out, checked FIRST and always honoured:
    the feature is never offered here, whatever `auth.workspace_signer` happens to hold, so a plain
    404 is the honest answer. Otherwise (`on`, the default) a missing signer means the signing key
    is missing or invalid on a server that is supposed to offer the feature: that is a
    misconfiguration, never "disabled", so it fails closed with 503 instead of being silently
    reinterpreted as 404 (main.default_auth logs why at startup)."""
    if settings.workspace_selection == "off":
        raise not_found()  # the feature is not configured on this server
    if auth.workspace_signer is not None:
        return auth.workspace_signer
    raise ApiError(
        503,
        ErrorCode.SERVICE_UNAVAILABLE,
        "Workspace selection is unavailable",
        detail="workspace_context_key is missing or invalid on this server.",
    )


def _usable(workspace: Workspace, user: CurrentUser) -> frozenset[str]:
    """The portal roles this ACCOUNT may use there: token roles that the tenant's own row grants."""
    return effective_roles(user.roles, workspace.roles) & PORTAL_ROLE_SET


def _memberships(auth: Auth, subject: str) -> list[Workspace]:
    """BAM's candidate memberships, or NONE when the directory refuses (too many, unavailable): a
    refusal is a denial, never a truncated or default list."""
    try:
        return list(auth.workspaces.memberships(subject))
    except (OverflowError, PlatformUnavailableError):
        return []


@router.get("", response_model=WorkspaceList)
def list_workspaces(request: Request, user: Account) -> WorkspaceList:
    auth = _auth(request)
    _signer_or_fail_closed(auth, request.app.state.settings)
    eligible = [w for w in _memberships(auth, user.keycloak_sub) if _usable(w, user)]
    return WorkspaceList(
        decision=decide(eligible),
        workspaces=[
            WorkspaceOut(tenant_id=w.tenant_id, name=w.tenant_name, roles=sorted(_usable(w, user)))
            for w in eligible
        ],
    )


@router.post("/select", response_model=Selected)
def select_workspace(body: SelectBody, request: Request, user: Account) -> Selected:
    auth = _auth(request)
    signer = _signer_or_fail_closed(auth, request.app.state.settings)
    if user.session_id is None:
        raise wrong_portal()
    # the requested id only selects among BAM's own candidates; anything else is "not found"
    target = next(
        (w for w in _memberships(auth, user.keycloak_sub) if w.tenant_id == body.tenant_id),
        None,
    )
    if target is None:
        raise not_found()
    roles = _usable(target, user)
    if not roles:
        raise not_found()
    if ROLE_ADMIN in roles:  # entering a privileged context needs a recent authentication
        settings = request.app.state.settings
        if settings.workspace_privileged_acr:  # an approved assurance policy: acr AND freshness
            require_assurance(
                user,
                minimum=settings.workspace_privileged_acr,
                max_age=settings.workspace_privileged_max_age,
            )
        else:  # freshness only: NOT an assurance level (see settings.workspace_privileged_acr)
            _require_recent_authentication(user, settings.workspace_privileged_max_age)
    chosen = CurrentUser(
        **{
            **user.__dict__,
            "tenant_id": target.tenant_id,
            "user_id": target.user_id,
            "via_context": True,
        }
    )
    bind_request_tenant(target.tenant_id)  # the target's own principal does the validation
    granted = auth.directory.sync(chosen)  # raises: tenant suspended, deactivated, no membership
    if granted is not None and not (effective_roles(user.roles, granted) & PORTAL_ROLE_SET):
        raise ApiError(403, ErrorCode.WRONG_PORTAL, "This account has no role in that workspace")
    auth.sessions.admit(chosen, request)  # enrol the session in THIS tenant (limits, revocation)
    context = signer.mint(
        sid=user.session_id,
        subject=user.keycloak_sub,
        tenant_id=target.tenant_id,
        user_id=target.user_id,
    )
    return Selected(
        context=context,
        expires_in=signer.ttl,
        tenant_id=target.tenant_id,
        name=target.tenant_name,
        roles=sorted(roles),
    )
