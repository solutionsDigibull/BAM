"""SBAM API app factory. Run: `uvicorn sbam_api.main:create_app --factory`.

Feature modules are never registered here: each `sbam_api.<module>` that exposes `router` is
discovered and mounted under /api/v1.
"""

import importlib
import logging
import pkgutil
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from types import ModuleType

from fastapi import APIRouter, FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from sbam_contracts.api import API_BASE

import sbam_api
from sbam_api.audit.security import AuditLogSecurityAudit
from sbam_api.core.api_docs import docs_options, install_docs_security
from sbam_api.core.auth import (
    DOCS_CLIENT,
    POLICIES,
    Auth,
    Jwks,
    NoOrgs,
    NoRevocations,
    NoSessionGate,
    NoUserAdmin,
    SessionGate,
    SessionRevocations,
    TokenVerifier,
)
from sbam_api.core.auth_cache import AuthStateCache
from sbam_api.core.bulkhead import configure as configure_bulkheads
from sbam_api.core.errors import install_error_handlers
from sbam_api.core.health import Check, default_checks, health_router
from sbam_api.core.lifecycle import close_app_resources
from sbam_api.core.logging import configure_logging
from sbam_api.core.middleware import (
    BodyLimitMiddleware,
    CorrelationIdMiddleware,
    InternalOnlyMiddleware,
    NoStoreMiddleware,
    SecurityHeadersMiddleware,
)
from sbam_api.core.ratelimit import AuditThrottle, RateLimiter, SharedBudget
from sbam_api.core.request_session import RequestSessionMiddleware
from sbam_api.core.settings import (
    Settings,
    deployed_env,
    jwks_url,
    keycloak_realm_url,
    load_settings,
)
from sbam_api.core.telemetry import configure_telemetry
from sbam_api.core.workspace import NoWorkspaces, WorkspaceDirectory, WorkspaceSigner
from sbam_api.db.platform_access import PlatformWorkspaces
from sbam_api.db.session import app_sessions
from sbam_api.identity.keycloak_admin import KeycloakOrgs, KeycloakUsers
from sbam_api.identity.revocation import SqlSessionRevocations
from sbam_api.identity.service import SqlUserDirectory
from sbam_api.identity.session_gate import CentralSessionGate
from sbam_api.identity.workspace_directory import PlatformWorkspaceDirectory, SqlWorkspaceDirectory
from sbam_api.projects.repository import SqlMemberships
from sbam_api.registry.preflight import prerequisite_checks
from sbam_api.super_admin.grants import SqlSuperAdminGrants
from sbam_api.temporal.deps import app_temporal

_NOT_FEATURE_MODULES = {"core", "main"}


def discover_routers(package: ModuleType = sbam_api) -> list[APIRouter]:
    routers = []
    for info in sorted(pkgutil.iter_modules(package.__path__), key=lambda i: i.name):
        if info.name in _NOT_FEATURE_MODULES or info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{package.__name__}.{info.name}")
        router = getattr(module, "router", None)
        if isinstance(router, APIRouter):
            routers.append(router)
    return routers


def unguarded_routes(routers: list[APIRouter]) -> list[str]:
    """Routes with no policy dependency (core.auth.POLICIES) anywhere in their chain.

    Checked on the routers before mounting: a route's dependant already includes its router-level
    dependencies. A router that nests another via `include_router` holds it as a private
    `_IncludedRouter` wrapper, not a flat list of `APIRoute`, so this resolves through
    `iter_route_contexts` (the same resolver FastAPI's own OpenAPI generation uses) rather than
    walking `router.routes` directly -- otherwise every route nested one level down (e.g.
    `identity.router`'s workspace/approval/status sub-routers) is silently skipped.
    """

    def guarded(dependant: Dependant | None) -> bool:
        if dependant is None:
            return False
        return any(d.call in POLICIES or guarded(d) for d in dependant.dependencies)

    found: list[str] = []
    for router in routers:
        for context in iter_route_contexts(router.routes):
            if not isinstance(context.original_route, APIRoute):
                continue
            if not guarded(context.dependant):
                found.append(f"{sorted(context.methods or ())} {API_BASE}{context.path}")
    return found


def api_clients(settings: Settings) -> frozenset[str]:
    """The Keycloak clients (`azp`) the API accepts tokens from (#795); docs client in dev only."""
    clients = frozenset(settings.keycloak_clients)
    return clients if deployed_env(settings.sbam_env) else clients | {DOCS_CLIENT}


def default_auth(app: FastAPI, settings: Settings) -> Auth:
    """Production wiring: Keycloak JWKS, the users mirror (#49), Keycloak organizations and
    users, and project memberships (#50)."""
    # Denials and identity events go to audit_log (#41, ADR 0017); one sessionmaker per app.
    audit = AuditLogSecurityAudit(
        lambda: app_sessions(app.state), AuditThrottle(settings.audit_denied_per_minute)
    )
    secret = settings.keycloak_admin_client_secret
    kc = (
        (keycloak_realm_url(settings), settings.keycloak_admin_client_id, secret.get_secret_value())
        if secret
        else None
    )
    enforcing = session_enforcement_required(settings) or settings.session_enforcement == "on"
    if session_enforcement_required(settings) and settings.session_enforcement == "off":
        raise RuntimeError(
            "session_enforcement=off is refused when db_routing=on"
            ", joined_commands=required or the "
            "environment is deployed: revocation, epoch and operator-grant enforcement must be on"
        )
    if settings.db_routing == "on" and settings.workspace_context_key is None:
        logging.getLogger(
            __name__
        ).error(  # tenancy comes only from the BAM-signed workspace context
            "routing is ON but workspace_context_key is unset"
            ": no request can resolve a tenant (all denied)"
        )
    operator_sessions = None
    if enforcing and settings.operator_config is not None:
        from sbam_api.db.platform_access import PlatformOperator

        operator = PlatformOperator.from_config(settings.operator_config)
        app.state.platform_clients = [*getattr(app.state, "platform_clients", []), operator]
        operator_sessions = operator.sessions
    if settings.invitation_accept_config is not None:
        from sbam_api.db.platform_access import PlatformInvitations

        invitations = PlatformInvitations.from_config(settings.invitation_accept_config)
        app.state.platform_clients = [*getattr(app.state, "platform_clients", []), invitations]
        app.state.platform_invitations = invitations
    if enforcing and settings.db_routing == "on" and operator_sessions is None:
        logging.getLogger(
            __name__
        ).error(  # loud at boot: operator (super-admin) sessions cannot be admitted
            "routing is ON but operator_config is unset: super-admin requests will fail closed"
        )
    app.state.operator_sessions = (
        operator_sessions  # the platform admin-write channel (filetype import)
    )
    account_sessions = None
    if enforcing and settings.workspace_config is not None:
        from sbam_api.db.platform_access import PlatformAccounts

        accounts = PlatformAccounts.from_config(settings.workspace_config)
        app.state.platform_accounts = accounts
        app.state.platform_clients = [*getattr(app.state, "platform_clients", []), accounts]
        account_sessions = accounts.sessions
    if enforcing and settings.db_routing == "on" and account_sessions is None:
        logging.getLogger(
            __name__
        ).error(  # loud at boot: an account without a workspace cannot be admitted
            "routing is ON but workspace_config is unset"
            ": no-workspace account requests will fail closed"
        )
    central = (
        CentralSessionGate(
            lambda: app_sessions(app.state),
            str(settings.keycloak_issuer),
            operator_sessions,
            account_sessions,
        )
        if enforcing
        else None
    )
    app.state.session_authority = central
    gate: SessionGate = central if central is not None else NoSessionGate()
    # With session leases the legacy sid denylist (a platform table) is not consulted: leases carry
    # revocation per tenant and fixed-LOGIN tenant principals have no access to the denylist.
    revocations: SessionRevocations = (
        NoRevocations() if central else SqlSessionRevocations(lambda: app_sessions(app.state))
    )
    workspaces: WorkspaceDirectory
    if settings.workspace_config is not None:
        platform = PlatformWorkspaces.from_config(settings.workspace_config)
        app.state.platform_clients = [
            *getattr(app.state, "platform_clients", []),
            platform,
        ]  # disposed at shutdown (core.lifecycle)
        workspaces = PlatformWorkspaceDirectory(platform)
    elif settings.db_routing == "on":
        workspaces = (
            NoWorkspaces()
        )  # routed and no reviewed interface configured: deny, no fallback
    else:
        workspaces = SqlWorkspaceDirectory(lambda: app_sessions(app.state))
    key = settings.workspace_context_key
    signer: WorkspaceSigner | None = None
    if key is not None:
        try:
            signer = WorkspaceSigner(
                key.get_secret_value().encode(), settings.workspace_context_seconds
            )
        except ValueError as exc:
            # Malformed/too-short key: never crash the whole app over this (unrelated endpoints
            # must keep serving). The workspace endpoints alone fail closed (503), never a quiet
            # "feature not configured" 404 (identity/workspace_router._signer_or_fail_closed).
            logging.getLogger(__name__).error(
                "workspace_context_key is set but invalid (%s): workspace selection endpoints "
                "will answer 503 until it is fixed",
                exc,
            )
    elif settings.workspace_selection == "on":
        logging.getLogger(__name__).error(
            "WORKSPACE_SELECTION is on but workspace_context_key is unset: workspace selection "
            "endpoints will answer 503 until a key is provisioned"
        )
    return Auth(
        TokenVerifier(
            str(settings.keycloak_issuer),
            settings.keycloak_audience,
            Jwks(jwks_url(settings)),
            api_clients(settings),
            require_azp=settings.keycloak_require_azp or deployed_env(settings.sbam_env),
            trust_tenant_claim=settings.db_routing != "on",
        ),
        audit=audit,
        directory=SqlUserDirectory(lambda: app_sessions(app.state), audit),
        memberships=SqlMemberships(lambda: app_sessions(app.state)),
        revocations=revocations,
        sessions=gate,
        orgs=KeycloakOrgs(*kc) if kc else NoOrgs(),
        users=KeycloakUsers(*kc) if kc else NoUserAdmin(),
        state_cache=AuthStateCache(settings.auth_state_cache_seconds),
        workspaces=workspaces,
        workspace_signer=signer,
        super_admins=SqlSuperAdminGrants(lambda: app_sessions(app.state)),
    )


def session_enforcement_required(settings: Settings) -> bool:
    """R-F2-001: enforcement is coupled to the authority paths going live, not to an env guess.
    Routing-ON, required joined commands or a deployed environment ALWAYS run the session gate
    (`auto` cannot fall to NoSessionGate there and `off` is refused at startup)."""
    return (
        settings.db_routing == "on"
        or settings.joined_commands == "required"
        or (settings.session_enforcement == "auto" and deployed_env(settings.sbam_env))
        or deployed_env(settings.sbam_env)
    )


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    yield
    await close_app_resources(app.state)  # engines, routed pools, Temporal client (audit P1-5)


def create_app(
    settings: Settings | None = None,
    checks: Mapping[str, Check] | None = None,
    auth: Auth | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    configure_logging(settings.log_level)
    configure_bulkheads(settings)  # before the app serves: the limits are settings (#609)
    app = FastAPI(
        title="SBAM API",
        lifespan=_lifespan,  # shutdown only: startup is unchanged (nothing is built eagerly)
        # The API's own map is for dev and CI; a deployed environment does not publish it (A-15).
        **docs_options(settings),
        redoc_url=None,
        # FastAPI's built-in OpenTelemetry would add a second exporter to our provider, own spans,
        # and metrics/log exporters (logs can carry request bodies). core/telemetry.py owns tracing.
        telemetry={"auto_configure": False, "tracing": False, "metrics": False, "logs": False},
    )
    app.state.settings = settings
    app.state.joined_commands = None
    from sbam_api.core.joined_mode import AppLeaseMiddleware

    _attest = settings.bff_attestation_key
    app.add_middleware(
        AppLeaseMiddleware,
        attestation_key=_attest.get_secret_value().encode() if _attest is not None else None,
    )
    app.state.joined_mode = settings.joined_commands
    if settings.joined_commands == "required":
        from sbam_api.identity.joined_runtime import build_required_runtime

        app.state.joined_commands = build_required_runtime(app.state, settings)
    if (
        settings.recovery_lease_path is not None
    ):  # job grants are stamped / fenced by the same externally leased permit
        from sbam_api.core.job_command import set_recovery_fence
        from sbam_api.identity.production_boundary import FileLeaseRecoveryFence

        set_recovery_fence(FileLeaseRecoveryFence(settings.recovery_lease_path))
    install_docs_security(app, settings)  # the docs' Authorize button (#656)
    app.state.auth = auth or default_auth(app, settings)
    app.state.limiter = RateLimiter(
        settings.rate_limit_writes_per_minute,
        settings.rate_limit_llm_per_minute,
        # several replicas: the budget is the cluster's, counted in PostgreSQL (A-08, #554)
        shared=(
            SharedBudget(
                settings.rate_limit_writes_per_minute,
                settings.rate_limit_llm_per_minute,
                lambda: app_sessions(app.state),
                replicas=settings.sbam_api_replicas,
            )
            if settings.sbam_api_replicas > 1
            else None
        ),
    )
    install_error_handlers(app)
    app.state.health_engines = []
    app.state.health_checks = dict(
        checks
        if checks is not None
        else default_checks(
            settings,
            state=app.state,
            temporal_client=lambda: app_temporal(app.state),  # the app's client, not a second one
            engines=app.state.health_engines,
        )
    )
    app.include_router(
        health_router(
            app.state.health_checks,
            prerequisite_checks(lambda: app_sessions(app.state)) if checks is None else None,
        )
    )
    routers = discover_routers()
    if missing := unguarded_routes(routers):  # every route must say who may call it (E2.2)
        raise RuntimeError(f"routes without an authorization policy: {', '.join(missing)}")
    for router in routers:
        app.include_router(router, prefix=API_BASE)
    from sbam_api.core.features import FeatureGateMiddleware, parse_disabled

    app.state.disabled_features = parse_disabled(settings.disabled_features)
    app.add_middleware(FeatureGateMiddleware, disabled=app.state.disabled_features, base=API_BASE)
    # Last added runs first: correlation id wraps the body limit so a 413 also carries the id.
    app.add_middleware(
        BodyLimitMiddleware,
        max_bytes=settings.max_body_bytes,
        # The workbook import (E3.3) and a master document (E3.8) take a 15 MB file plus the
        # multipart framing.
        per_path={
            f"{API_BASE}/admin/masters/import": 16 * 1024 * 1024,
            f"{API_BASE}/admin/masters/parse": 16 * 1024 * 1024,  # the parse preview (#784)
            f"{API_BASE}/admin/master-documents": 16 * 1024 * 1024,
        },
    )
    app.add_middleware(NoStoreMiddleware)
    app.add_middleware(RequestSessionMiddleware)  # one session per request (A-12)
    # /internal/* only on the unpublished listener (#219), checked before a session opens.
    app.add_middleware(
        InternalOnlyMiddleware, prefix=f"{API_BASE}/internal", port=settings.sbam_internal_port
    )
    app.add_middleware(CorrelationIdMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)  # outermost: 413s and the 500 net carry them too
    configure_telemetry(app, settings)  # wraps the whole stack: one server span per request
    return app
