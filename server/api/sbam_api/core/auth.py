"""Authentication and the authorization chain (E2.2, TD §16, ADR 0002).

Token → tenant → portal role → project assignment → state guard. Every /api/v1 route declares a
policy dependency (`admin`, `fde`, `super_admin`, `internal`); `create_app` refuses to start
otherwise. Failures: 401 UNAUTHENTICATED (bad/missing token), 503 IDP_UNAVAILABLE (Keycloak down
and the token's key was never seen), 403 WRONG_PORTAL (wrong role), 404 NOT_FOUND (other tenant,
unassigned project, no tenant — identical to a missing resource), 423 via `locked()`.

The tables behind assignment and the audit log belong to later issues, so they sit behind ports
with fail-closed defaults: `MembershipLookup` (#50 project_members; default: no projects) and
`SecurityAudit` (#41 audit_log; default: a structured `sbam_api.security` log line).
`UserDirectory` (#49) mirrors the caller into `users` and refuses suspended or mismatched tenants;
`create_app` wires the SQL one, the default (tests) does nothing.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any, Protocol

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from fastapi import Depends, Request
from sbam_contracts.api import ErrorCode

from sbam_api.core.auth_cache import AuthState, AuthStateCache
from sbam_api.core.bulkhead import KEYCLOAK_JWKS, BulkheadFullError
from sbam_api.core.conventions import ApiError, not_found
from sbam_api.core.request_session import arm_request_guard, bind_request_tenant
from sbam_api.core.telemetry import set_request_context
from sbam_api.core.workspace import (
    CONTEXT_HEADER,
    EXPECTED_HEADER,
    NoWorkspaces,
    WorkspaceDirectory,
    WorkspaceSigner,
)
from sbam_api.db.repository import TenantContext
from sbam_api.db.write_guard import WriteAuthority

ALLOWED_ALGORITHMS = ["RS256"]
LEEWAY_SECONDS = 30
JWKS_LIFESPAN_SECONDS = 600
UNKNOWN_KID_COOLDOWN_SECONDS = 30  # a forged kid can make us refetch at most this often
MIN_RSA_BITS = 2048
ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_FDE = "super-admin", "sbam-admin", "sbam-fde"
# The roles SBAM's own database also records (`users.portal_roles`). Any other realm role in a token
# (offline_access, uma_authorization, ...) is passed through untouched.
PORTAL_ROLE_SET = frozenset({ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_FDE})
# The admin portal's Keycloak client (compose/keycloak/realm-bullm.json). Both portal clients put
# `sbam-api` in `aud`; `azp` names the client, and its tokens are refused on the FDE API (E15.3).
ADMIN_PORTAL_CLIENT = "sbam-admin"
# The FDE portal's Keycloak client: symmetric to the admin one (SF-F2). Each portal's APIs accept
# only its own client's tokens, even for a principal holding both roles.
FDE_PORTAL_CLIENT = "sbam-fde"
# The dev-only API docs client (compose/keycloak/seed.sh): allowed outside deployed envs (#795).
DOCS_CLIENT = "sbam-swagger"
log = logging.getLogger("sbam_api.security")


def unauthenticated() -> ApiError:
    return ApiError(
        401,
        ErrorCode.UNAUTHENTICATED,
        "Authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )


def idp_unavailable() -> ApiError:
    return ApiError(503, ErrorCode.IDP_UNAVAILABLE, "Identity provider unavailable; retry later")


def wrong_portal() -> ApiError:
    return ApiError(403, ErrorCode.WRONG_PORTAL, "This account cannot use this portal")


# --- Token verification ----------------------------------------------------------------------


class Jwks(jwt.PyJWKClient):
    """Keycloak's JWKS: cached 10 min, unknown-kid refetch at most every 30 s (PyJWT's cooldown).

    Also remembers the last good key set, so tokens signed with a known key keep verifying while
    Keycloak is down even after the cache lifespan ends.
    """

    def __init__(self, url: str) -> None:
        super().__init__(
            url,
            lifespan=JWKS_LIFESPAN_SECONDS,
            cooldown_duration=UNKNOWN_KID_COOLDOWN_SECONDS,
            timeout=3,
        )
        self.last_keys: list[jwt.PyJWK] = []

    def fetch_data(self) -> Any:
        """The network fetch, behind a bulkhead: a hung Keycloak on a cold cache or an unknown kid
        holds at most `KEYCLOAK_JWKS.limit` request threads. A full bulkhead reads like Keycloak
        being down: tokens signed with a known key still verify, others get 503 (N-02b)."""
        try:
            with KEYCLOAK_JWKS.slot():
                return super().fetch_data()
        except BulkheadFullError:
            raise jwt.PyJWKClientConnectionError("JWKS fetch bulkhead is full") from None

    def get_signing_keys(self, refresh: bool = False) -> list[jwt.PyJWK]:
        keys = super().get_signing_keys(refresh)
        self.last_keys = keys
        return keys

    def key_for(self, token: str) -> jwt.PyJWK:
        try:
            return self.get_signing_key_from_jwt(token)
        except jwt.PyJWKClientConnectionError:
            kid = jwt.get_unverified_header(token).get("kid")
            known = self.match_kid(self.last_keys, kid) if kid else None
            if known is None:
                raise idp_unavailable() from None
            return known
        except (jwt.PyJWKClientError, jwt.PyJWTError):
            raise unauthenticated() from None


@dataclass(frozen=True)
class CurrentUser:
    user_id: uuid.UUID
    keycloak_sub: str
    tenant_id: uuid.UUID | None
    roles: frozenset[str]
    assigned_project_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)
    username: str | None = None
    email: str | None = None
    display_name: str | None = None
    session_id: str | None = None  # Keycloak `sid`: a new value means a new login
    client_id: str | None = None  # `azp`: the Keycloak client the token was issued to
    acr: str | None = None  # signed authentication context; only known realm values are assurance
    auth_time: int | None = None  # active authentication time, independent of access-token `iat`
    email_verified: bool = False
    via_context: bool = False  # tenant/user chosen by a server-signed workspace context

    def context(self, project_id: uuid.UUID | None = None) -> TenantContext:
        """For the tenant-scoped repository (#36). Only call on tenant routes."""
        if self.tenant_id is None:
            raise not_found()
        return TenantContext(self.tenant_id, project_id)


def _tenant(claims: dict[str, Any]) -> uuid.UUID | None:
    """Exactly one tenant UUID in the claim (org alias = tenant UUID, ADR 0002); else none."""
    orgs = claims.get("tenant_id")
    if not (isinstance(orgs, list) and len(orgs) == 1 and isinstance(orgs[0], str)):
        return None
    try:
        return uuid.UUID(orgs[0])
    except ValueError:
        return None


def _text(value: Any, limit: int = 254) -> str | None:
    """A short claim string (RFC 5321 caps an address at 254), else None."""
    return value if isinstance(value, str) and 0 < len(value) <= limit else None


def _auth_time(value: Any) -> int | None:
    # bool is an int subclass; strings/floats are not signed integer authentication timestamps.
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2**63:
        return value
    return None


class TokenVerifier:
    def __init__(
        self,
        issuer: str,
        audience: str,
        jwks: Jwks,
        clients: frozenset[str] | None = None,
        require_azp: bool = True,
        trust_tenant_claim: bool = True,
    ) -> None:
        # Isolation: Keycloak is the IdP (identity, credentials, MFA), never the source of tenancy.
        # With `trust_tenant_claim=False` (fixed-LOGIN routing) the token's `tenant_id` claim is
        # IGNORED: the tenant comes only from the BAM-signed, session-bound workspace context
        # (`_apply_workspace`), resolved from BAM's own membership rows. Zero memberships therefore
        # means no tenant: denied.
        self.trust_tenant_claim = trust_tenant_claim
        self.issuer = issuer
        self.audience = audience
        self.jwks = jwks
        self.clients = clients  # allowed `azp` values (#795); None: any client
        self.require_azp = require_azp  # with an allowlist, a token naming no client is refused

    def verify(self, token: str) -> CurrentUser:
        """A user from a valid access token; raises 401/503 ApiErrors. Never logs the token."""
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise unauthenticated() from None
        if header.get("alg") not in ALLOWED_ALGORITHMS:  # none / HS* refused before any key lookup
            raise unauthenticated()
        key = self.jwks.key_for(token)
        if not isinstance(key.key, RSAPublicKey) or key.key.key_size < MIN_RSA_BITS:
            raise unauthenticated()
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key.key,
                algorithms=ALLOWED_ALGORITHMS,
                audience=self.audience,
                issuer=self.issuer,
                leeway=LEEWAY_SECONDS,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
            user_id = uuid.UUID(claims["sub"])  # Keycloak subjects are UUIDs
        except (jwt.PyJWTError, ValueError):
            raise unauthenticated() from None
        azp = claims.get("azp")
        # Keycloak always sets `azp`. With a client allowlist a missing or unlisted client is
        # refused (A-14); there is no production bypass.
        if self.clients is not None and (
            azp not in self.clients if (azp is not None or self.require_azp) else False
        ):
            raise unauthenticated()
        roles = claims.get("realm_access", {}).get("roles", [])
        return CurrentUser(
            user_id=user_id,
            keycloak_sub=claims["sub"],
            tenant_id=_tenant(claims) if self.trust_tenant_claim else None,
            roles=frozenset(r for r in roles if isinstance(r, str)),
            username=_text(claims.get("preferred_username")),
            email=_text(claims.get("email")),
            display_name=_text(claims.get("name")) or _text(claims.get("preferred_username")),
            session_id=_text(claims.get("sid"), 64),
            client_id=_text(claims.get("azp"), 255),
            acr=_text(claims.get("acr"), 64),
            auth_time=_auth_time(claims.get("auth_time")),
            email_verified=claims.get("email_verified") is True,
        )


# --- Ports -----------------------------------------------------------------------------------


class MembershipLookup(Protocol):
    def assigned_projects(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> frozenset[uuid.UUID]:
        """Project ids the user is assigned to, within the tenant (#50: project_members)."""
        ...


class NoMemberships:
    """No membership store (tests, no DB): nobody is assigned, so FDE project routes answer 404."""

    def assigned_projects(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> frozenset[uuid.UUID]:
        return frozenset()


class SecurityAudit(Protocol):
    def denied(self, *, actor: CurrentUser, route: str, target: str | None, reason: str) -> None:
        """Record a denied access (#41 writes it to audit_log)."""
        ...

    def event(
        self,
        *,
        actor: str,
        tenant_id: uuid.UUID | None,
        action: str,
        entity: str,
        entity_id: str,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
    ) -> None:
        """Record an identity event: LOGIN, TENANT_CREATED, TENANT_STATUS_CHANGED (#41)."""
        ...


class LogSecurityAudit:
    """Until #41 lands: one structured warning per denial (actor = sub, never the token)."""

    def denied(self, *, actor: CurrentUser, route: str, target: str | None, reason: str) -> None:
        log.warning(
            "access denied",
            extra={"actor": actor.keycloak_sub, "route": route, "target": target, "reason": reason},
        )

    def event(
        self,
        *,
        actor: str,
        tenant_id: uuid.UUID | None,
        action: str,
        entity: str,
        entity_id: str,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
    ) -> None:
        log.info(
            "audit",
            extra={
                "actor": actor,
                "action": action,
                "entity": f"{entity}:{entity_id}",
                "detail": {"tenant_id": str(tenant_id), "before": before, "after": after},
            },
        )


class UserDirectory(Protocol):
    def sync(self, user: CurrentUser) -> frozenset[str] | None:
        """Mirror a tenant user on each request; raise 403 for a suspended or mismatched tenant.
        Returns the portal roles the database grants the user (A-04), or None when there is no
        mirror to ask."""
        ...


class NoDirectory:
    def sync(self, user: CurrentUser) -> frozenset[str] | None:
        return None


class OrgDirectory(Protocol):
    def create(self, tenant_id: uuid.UUID, name: str) -> str:
        """Create the tenant's Keycloak organization (alias = tenant id); its id. 503 on failure."""
        ...

    def delete(self, org_id: str) -> None:
        """Compensating delete when the tenant row can't be committed."""
        ...


class NoOrgs:
    """Keycloak admin credentials not configured: tenant creation answers 503."""

    def create(self, tenant_id: uuid.UUID, name: str) -> str:
        raise idp_unavailable()

    def delete(self, org_id: str) -> None:
        return None


class UserAdmin(Protocol):
    """Keycloak users of a tenant (E2.4). Every method answers 503 IDP_UNAVAILABLE on failure."""

    def invite(self, tenant_id: uuid.UUID, org_id: str | None, email: str, roles: list[str]) -> str:
        """Create the user in the tenant's organization and send the invite; their id. 409
        USER_EXISTS when the email is taken."""
        ...

    def invite_owned(
        self, tenant_id: uuid.UUID, org_id: str | None, email: str, roles: list[str], operation: str
    ) -> str:
        """`invite` with the provisioning marker, so `find_owned` can prove which intent created the
        account."""
        ...

    def find_owned(self, tenant_id: uuid.UUID, email: str, operation: str) -> str | None:
        """The account created for exactly this intent (email, operation marker, tenant), else
        None."""
        ...

    def set_roles(self, user_id: str, before: list[str], after: list[str]) -> None: ...

    def set_enabled(self, user_id: str, enabled: bool) -> None: ...

    def logout(self, user_id: str) -> None:
        """Revoke all the user's sessions."""
        ...

    def delete(self, user_id: str) -> None:
        """Compensating delete when the users row can't be committed."""
        ...


class NoUserAdmin:
    """Keycloak admin credentials not configured: user changes answer 503."""

    def invite(self, tenant_id: uuid.UUID, org_id: str | None, email: str, roles: list[str]) -> str:
        raise idp_unavailable()

    def invite_owned(
        self, tenant_id: uuid.UUID, org_id: str | None, email: str, roles: list[str], operation: str
    ) -> str:
        raise idp_unavailable()

    def find_owned(self, tenant_id: uuid.UUID, email: str, operation: str) -> str | None:
        raise idp_unavailable()

    def set_roles(self, user_id: str, before: list[str], after: list[str]) -> None:
        raise idp_unavailable()

    def set_enabled(self, user_id: str, enabled: bool) -> None:
        raise idp_unavailable()

    def logout(self, user_id: str) -> None:
        raise idp_unavailable()

    def delete(self, user_id: str) -> None:
        return None


class SessionRevocations(Protocol):
    """Sessions that signed out (A-32): their access tokens are refused before `exp`."""

    def is_revoked(self, sid: str) -> bool: ...

    def revoke(self, sid: str, keycloak_sub: str) -> None: ...


class SessionGate(Protocol):
    """Server-authoritative session admission (M6): raise 401 when the session may not act."""

    def admit(self, user: "CurrentUser", request: Request) -> object | None: ...

    def revoke_current(self, user: "CurrentUser") -> None: ...

    def revoke_all(self, user: "CurrentUser") -> int: ...


class NoSessionGate:
    """Session enforcement off (development/test default): behaviour is unchanged."""

    def admit(self, user: "CurrentUser", request: Request) -> object | None:
        return None

    def revoke_current(self, user: "CurrentUser") -> None:
        return None

    def revoke_all(self, user: "CurrentUser") -> int:
        return 0


class NoRevocations:
    """No database behind the auth (unit tests of the verifier): nothing is revoked."""

    def is_revoked(self, sid: str) -> bool:
        return False

    def revoke(self, sid: str, keycloak_sub: str) -> None:
        return None


class SuperAdminGrants(Protocol):
    """The allow-list of Keycloak subjects that may act as super-admin (ADR 0049)."""

    def is_granted(self, keycloak_sub: str) -> bool: ...


class NoSuperAdmins:
    """No allow-list behind the auth: nobody is a super-admin (fail closed, ADR 0049)."""

    def is_granted(self, keycloak_sub: str) -> bool:
        return False


@dataclass
class Auth:
    verifier: TokenVerifier
    memberships: MembershipLookup = field(default_factory=NoMemberships)
    audit: SecurityAudit = field(default_factory=LogSecurityAudit)
    directory: UserDirectory = field(default_factory=NoDirectory)
    orgs: OrgDirectory = field(default_factory=NoOrgs)
    users: UserAdmin = field(default_factory=NoUserAdmin)
    state_cache: AuthStateCache = field(default_factory=lambda: AuthStateCache(0))  # off (A-12)
    revocations: SessionRevocations = field(default_factory=NoRevocations)
    sessions: SessionGate = field(default_factory=NoSessionGate)
    workspaces: WorkspaceDirectory = field(default_factory=NoWorkspaces)
    workspace_signer: WorkspaceSigner | None = None  # None: workspace selection is off
    super_admins: SuperAdminGrants = field(default_factory=NoSuperAdmins)


# --- Dependencies ----------------------------------------------------------------------------


def _verified(request: Request) -> tuple[Auth, CurrentUser]:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise unauthenticated()
    auth: Auth = request.app.state.auth
    return auth, auth.verifier.verify(token.strip())


def verified_identity(request: Request) -> CurrentUser:
    """A verified ACCOUNT with no tenant: the workspace list/select routes. The token's tenant claim
    list is deliberately ignored (BAM's membership rows are the authority) and no workspace context
    is applied; the platform channel (super-admin) never selects a customer workspace."""
    auth, user = _verified(request)
    if ROLE_SUPER_ADMIN in user.roles:
        raise wrong_portal()
    account = CurrentUser(**{**user.__dict__, "tenant_id": None})
    if user.session_id is not None and auth.revocations.is_revoked(user.session_id):
        raise unauthenticated()
    request.state.session_state = auth.sessions.admit(
        account, request
    )  # the account authority: revoked => 401
    limiter = getattr(request.app.state, "limiter", None)
    if limiter is not None:
        limiter.check(str(user.user_id), request.method, request.url.path, privileged=False)
    return account


def _apply_workspace(request: Request, auth: Auth, user: CurrentUser) -> CurrentUser:
    """Replace the token's tenant by the SERVER-SELECTED workspace, when one is presented.

    The context proves only that this server once selected (tenant, membership row) for exactly this
    session and subject; every later check (tenant active, membership active, roles granted in that
    tenant, session lease) still runs on this request. Anything wrong is one 401: no oracle."""
    presented = request.headers.get(CONTEXT_HEADER)
    if presented is None:
        return user
    signer = auth.workspace_signer
    if signer is None or ROLE_SUPER_ADMIN in user.roles:
        raise unauthenticated()
    claim = signer.verify(presented)
    if (
        claim is None
        or user.session_id is None
        or claim.sid != user.session_id
        or claim.subject != user.keycloak_sub
    ):
        raise unauthenticated()
    expected = request.headers.get(EXPECTED_HEADER)
    if expected is not None and expected != str(claim.tenant_id):
        # a request from a page that still shows another workspace: refuse, never reinterpret
        raise ApiError(
            409, ErrorCode.CONFLICT, "Workspace changed", detail="Reload the selected workspace."
        )
    return CurrentUser(
        **{
            **user.__dict__,
            "tenant_id": claim.tenant_id,
            "user_id": claim.user_id,
            "via_context": True,
        }
    )


def current_user(request: Request) -> CurrentUser:
    auth, user = _verified(request)
    user = _apply_workspace(request, auth, user)
    if user.tenant_id is not None:  # verified: before the revocation and membership lookups
        bind_request_tenant(user.tenant_id)
    if user.session_id is not None and auth.revocations.is_revoked(user.session_id):
        raise unauthenticated()  # signed out: the token is good until `exp`, the session is not
    # server-authoritative idle/absolute/revocation (M6): a tenant request through the tenant
    # authority, a platform operator (super-admin, no tenant) through the operator authority (ADR
    # 0049), and a verified account that has NOT selected a workspace through the ACCOUNT authority
    # (fail-closed), so a revoked or logged-out-everywhere cookie is a 401 on `/me` too.
    request.state.session_state = auth.sessions.admit(user, request)
    # after verify: a forged token spends nobody's budget
    limiter = getattr(request.app.state, "limiter", None)
    if limiter is not None:
        limiter.check(
            str(user.user_id),
            request.method,
            request.url.path,
            privileged=bool(user.roles & {ROLE_ADMIN, ROLE_SUPER_ADMIN}),
        )
    if user.tenant_id is not None:
        set_request_context(tenant_id=str(user.tenant_id))  # logs + span, only after verification
        state = auth.state_cache.get(user.keycloak_sub, user.session_id, user.tenant_id)
        if state is None:
            assigned = auth.memberships.assigned_projects(user.tenant_id, user.user_id)
            user = CurrentUser(**{**user.__dict__, "assigned_project_ids": assigned})
            granted = auth.directory.sync(user)  # raises for a deactivated user: never cached
            state = AuthState(assigned, granted)
            auth.state_cache.put(user.keycloak_sub, user.session_id, state, user.tenant_id)
        else:
            user = CurrentUser(
                **{**user.__dict__, "assigned_project_ids": state.assigned_project_ids}
            )
        if state.granted_roles is not None:
            user = CurrentUser(
                **{**user.__dict__, "roles": effective_roles(user.roles, state.granted_roles)}
            )
    if user.tenant_id is not None and request.method not in {"GET", "HEAD", "OPTIONS"}:
        gate = auth.sessions
        arm_request_guard(
            WriteAuthority(
                tenant_id=user.tenant_id,
                user_id=user.user_id,
                roles=user.roles,
                sid=user.session_id,
                issuer=getattr(gate, "issuer", None),
                subject=user.keycloak_sub,
            )
        )
    return user


def effective_roles(token_roles: frozenset[str], granted: frozenset[str]) -> frozenset[str]:
    """What a signed token may do: its portal roles that SBAM's database still grants, plus its
    other realm roles. A role removed in SBAM (E2.4) is gone on the next request, not when the
    access token expires (up to 5 minutes); a role only the database has is never added (A-04)."""
    return (token_roles - PORTAL_ROLE_SET) | (token_roles & PORTAL_ROLE_SET & granted)


CurrentUserDep = Annotated[CurrentUser, Depends(current_user)]


def require_portal_client(user: CurrentUser, allowed: frozenset[str]) -> None:
    """The ONE place the per-surface client binding (`azp`) is defined: a positive allowlist, no
    role or client exception. A token for another client (or none) is the wrong portal."""
    if user.client_id not in allowed:
        raise wrong_portal()


_ADMIN_SURFACE = frozenset({ADMIN_PORTAL_CLIENT})
_FDE_SURFACE = frozenset({FDE_PORTAL_CLIENT})
_BOTH_PORTALS = frozenset({ADMIN_PORTAL_CLIENT, FDE_PORTAL_CLIENT})


def admin(user: CurrentUserDep) -> CurrentUser:
    """Admin portal APIs (`/admin/...`, tenant-scoped): sbam-admin, or super-admin, on the admin
    portal's client (a dual-role FDE-portal token is the wrong portal)."""
    if not user.roles & {ROLE_ADMIN, ROLE_SUPER_ADMIN}:
        raise wrong_portal()
    require_portal_client(user, _ADMIN_SURFACE)
    if user.tenant_id is None:
        raise not_found()
    return user


def fde(user: CurrentUserDep) -> CurrentUser:
    """FDE portal APIs (`/projects/{project_id}/...`): sbam-fde in a tenant, on the FDE portal's
    client (positive match: no other client is admitted)."""
    if ROLE_FDE not in user.roles:
        raise wrong_portal()
    require_portal_client(user, _FDE_SURFACE)
    if user.tenant_id is None:
        raise not_found()
    return user


def super_admin(request: Request, user: CurrentUserDep) -> CurrentUser:
    """Platform APIs (`/admin/tenants`): super-admin, no tenant needed. Super-admin signs in through
    the admin portal's client and is admitted by that real `azp`, not by a role exception. AND a row
    in `super_admin_grants` (ADR 0049): read on every call, no cache, so removing it denies the next
    request. Every refusal is audited; the caller always sees the same 403 either way."""
    auth: Auth = request.app.state.auth
    route = f"{request.method} {request.url.path}"
    if ROLE_SUPER_ADMIN not in user.roles:
        auth.audit.denied(actor=user, route=route, target=None, reason="super_admin_role_missing")
        raise wrong_portal()
    require_portal_client(user, _ADMIN_SURFACE)
    if not auth.super_admins.is_granted(user.keycloak_sub):
        auth.audit.denied(actor=user, route=route, target=None, reason="super_admin_not_granted")
        raise wrong_portal()
    return user


def admin_or_fde(user: CurrentUserDep) -> CurrentUser:
    """Platform data both portals read (`/admin/filetypes`): sbam-admin, super-admin or sbam-fde,
    on either portal's client. Any other client or account is the wrong portal."""
    if not user.roles & {ROLE_ADMIN, ROLE_SUPER_ADMIN, ROLE_FDE}:
        raise wrong_portal()
    require_portal_client(user, _BOTH_PORTALS)
    return user


def authenticated(user: CurrentUserDep) -> CurrentUser:
    """Any signed-in user, whatever the portal (`/me`)."""
    return user


def internal() -> None:
    """The route authenticates the caller itself (signed URL, hook secret); no user token."""


POLICIES: frozenset[Callable[..., Any]] = frozenset(
    {admin, fde, super_admin, admin_or_fde, authenticated, internal, verified_identity}
)


def project_access(
    project_id: str, request: Request, user: Annotated[CurrentUser, Depends(fde)]
) -> uuid.UUID:
    """The FDE's assigned project from the path. Other tenant, unassigned, malformed id: 404."""
    try:
        pid = uuid.UUID(project_id)
    except ValueError:
        raise not_found() from None
    if pid.version != 7 or pid not in user.assigned_project_ids:
        if pid.version == 7:  # a real-looking id the caller may not see: worth an audit entry
            request.app.state.auth.audit.denied(
                actor=user, route=request.url.path, target=str(pid), reason="not assigned"
            )
        raise not_found()
    set_request_context(project_id=str(pid))
    return pid
