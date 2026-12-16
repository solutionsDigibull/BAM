"""Environment-driven settings. Secrets come from env / Docker secrets only, never from code."""

import ipaddress
import secrets
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import AnyHttpUrl, Field, SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from sbam_api.connections.crypto import KeyRing, SecretsKeyError

# The only environments where the deterministic LLM mock (and the dev PostHog shortcut) may run,
# the same list as sbam-llm-mock and `STUB_ENVS`. An allowlist, so a spelling nobody listed
# ("prod-eu", "live", " production") counts as deployed and fails closed.
DEV_ENVS = frozenset({"development", "test", "ci"})


PLACEHOLDER = "change-me"  # what compose/.env.example ships for every secret


def deployed_env(env: str) -> bool:
    """True unless `env` (trimmed, case-insensitive) is one of `DEV_ENVS`."""
    return env.strip().lower() not in DEV_ENVS


def loopback_host(url: str) -> bool:
    """True when `url` points at this machine (localhost, any 127.x/::1 address, or 0.0.0.0): no
    browser elsewhere can reach it. An unparseable URL counts as local too, so it never ships."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return True
    if not host or host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False  # a DNS name
    return ip.is_loopback or ip.is_unspecified


class SettingsError(RuntimeError):
    """Startup configuration is missing or invalid. Names the variables, never their values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = Field(min_length=1)
    storage_root: Path
    # Storage (#37): switching to S3 is config only. No signing key = signed downloads off (503).
    storage_backend: Literal["local", "s3"] = "local"
    storage_signing_key: SecretStr | None = None
    s3_bucket: str | None = None
    s3_endpoint_url: AnyHttpUrl | None = None
    # Server-side encryption of every object written to S3 (audit R4). `none` leaves it to the
    # bucket's default and is refused in a deployed environment.
    s3_sse: Literal["AES256", "aws:kms", "none"] = "AES256"
    s3_kms_key_id: str | None = None
    temporal_host: str = Field(pattern=r"^[^:\s]+:\d+$", description="host:port")
    # Temporal (#40): Compose creates namespace `sbam` and registers the search attributes.
    temporal_namespace: str = Field(default="sbam", min_length=1)
    temporal_search_attributes: bool = True
    enable_ping: bool = False  # sample command POST …/runs/ping; local/dev only
    keycloak_issuer: AnyHttpUrl
    keycloak_audience: str = Field(min_length=1)
    # The issuer above must equal the tokens' `iss` (the browser-facing URL). The API fetches keys
    # from inside the network, so the JWKS URL can differ; default: <issuer>/protocol/.../certs.
    keycloak_jwks_url: AnyHttpUrl | None = None
    # The Keycloak clients (`azp`) whose tokens the API accepts (#795); JSON list in the env.
    keycloak_clients: list[str] = Field(default_factory=lambda: ["sbam-admin", "sbam-fde"])
    # Tenant creation (#49) manages Keycloak organizations as a service account. The realm URL as
    # seen from inside the network (default: the issuer). No secret = tenant creation answers 503.
    keycloak_internal_url: AnyHttpUrl | None = None
    keycloak_admin_client_id: str = Field(default="sbam-api-admin", min_length=1)
    keycloak_admin_client_secret: SecretStr | None = None
    # Uploads (#61): tusd calls the hook endpoint with this secret; no secret = hooks and upload
    # tokens answer 503. The browser reaches tusd at `tusd_public_url`.
    tusd_hook_secret: SecretStr | None = None
    # Project connections (#764, ADR 0030): the master keyring, `*active_id:base64,old_id:base64`.
    # Deployed it is the Docker secret `sbam_secrets_keys` (SECRETS_KEYS_FILE); one secret, and the
    # active key is marked inside it, so a rotation is one atomic edit.
    secrets_keys: SecretStr | None = None
    # The key that signs upload tokens, separate from the hook secret (A-14) so rotating or leaking
    # one never touches the other. Unset in a dev environment it falls back to the hook secret; a
    # deployed environment must set its own.
    upload_token_key: SecretStr | None = None
    tusd_public_url: str = "http://localhost:1080/files/"
    # The unpublished listener that alone serves /api/v1/internal/* (#219, sbam_api.serve).
    sbam_internal_port: int = Field(default=8001, ge=1, le=65535)
    # List cursors are HMAC-signed (core.conventions.encode_cursor).
    # ponytail: a random key per process when unset, so cursors die on restart (the client starts
    # again at page 1). Replicas must share one key or a cursor signed by one fails on another, so
    # SBAM_API_REPLICAS above 1 refuses to start without CURSOR_SECRET (A-15); blank = unset.
    cursor_secret: SecretStr = Field(default_factory=lambda: SecretStr(secrets.token_hex(32)))
    sbam_api_replicas: int = Field(default=1, ge=1)
    max_body_bytes: int = Field(default=10 * 1024 * 1024, ge=1)
    # Operations this deployment does not run yet (core/features.py): answered 503
    # FEATURE_UNAVAILABLE, hidden in the UI.
    disabled_features: str = ""
    # Per-user request budgets (A-08, core/ratelimit.py), per minute, per API process; 0 = off.
    rate_limit_writes_per_minute: int = Field(default=120, ge=0)
    rate_limit_llm_per_minute: int = Field(default=10, ge=0)
    # access_denied audit rows written per actor per minute; further denials are only logged.
    audit_denied_per_minute: int = Field(default=30, ge=0)
    # The API's PostgreSQL pool, per process (A-12). Sync handlers run on a 40-thread pool and one
    # request holds one session, so the pool should cover a busy moment: 10 steady + 20 burst = 30
    # connections per replica. Mind `max_connections` on the server when running several replicas.
    database_pool_size: int = Field(default=10, ge=1, le=200)
    # Fixed-LOGIN tenant routing (M3). off = the legacy shared engine; shadow = legacy serves, a
    # bounded read-only probe checks the tenant principal; on = every session is the verified
    # tenant's own principal and the legacy engine is never opened (fail closed, no fallback).
    db_routing: Literal["off", "shadow", "on"] = "off"
    # PostgreSQL transport policy (audit R3): `auto` = verified TLS whenever SBAM_ENV is deployed.
    db_tls: Literal["auto", "required", "off"] = "auto"
    db_routing_config: Path | None = None  # trusted JSON: bindings + secret directory (0600)
    db_routing_connection_budget: int = Field(default=24, ge=1, le=32)  # process-wide sockets
    db_routing_pool_size: int = Field(default=1, ge=1, le=8)  # per principal
    db_routing_idle_seconds: float = Field(default=120.0, gt=0)
    # Server-authoritative customer session enforcement (M6): idle/absolute limits per role, human
    # activity only, logout-everywhere. `auto` = on whenever SBAM_ENV is a deployed environment.
    session_enforcement: Literal["auto", "on", "off"] = "auto"
    # Ordered authority locks around every tenant write (M5). `auto` = on when deployed or when
    # fixed-LOGIN routing is on; a write without an acquired authority is refused when armed.
    write_guard: Literal["auto", "on", "off"] = "auto"
    # Joined customer command. `required`: every migrated writer route runs ONLY through it (fail
    # closed, no legacy fallback); needs fixed-LOGIN routing and the recovery lease file.
    joined_commands: Literal["off", "required"] = "off"
    # SF-13: mandatory approval for the admin role. `on` = no generic route may grant or elevate to
    # `sbam-admin`; admins are created only through the approval flow (intent/OTP/executor). `auto`
    # (default) = secure-by-default: ENFORCED whenever SBAM_ENV is a deployed environment, off in
    # local/dev and tests (legacy additive behaviour). `off` = explicitly disabled (legacy tests).
    require_admin_approval: Literal["auto", "on", "off"] = "auto"
    recovery_lease_path: Path | None = None
    invitation_accept_config: Path | None = None  # trusted JSON (0600): the invitation-accept LOGIN
    operator_config: Path | None = (
        None  # trusted JSON (0600) for the operator-authority LOGIN (ADR 0049)
    )
    # BFF attestation key (shared with the BFF only). Set: an app lease counts only with a fresh
    # BFF HMAC.
    bff_attestation_key: SecretStr | None = None
    # Workspace selection (one account, several tenants): on everywhere by default (owner decision
    # 2026-12-16), matching the client's WORKSPACE_SELECTION. `off` is a deliberate, explicit
    # opt-out; it is never implied by a missing or invalid workspace_context_key below, which
    # instead fails the workspace endpoints closed (503, never a silent "feature disabled" 404):
    # see main.default_auth and identity.workspace_router._signer_or_fail_closed.
    workspace_selection: Literal["on", "off"] = "on"
    # The context key signs the server-issued workspace context. Unset or malformed: with
    # workspace_selection=on (the default) the workspace endpoints fail closed; with it explicitly
    # `off` only the single-tenant claim path exists, same as before this field existed.
    workspace_context_key: SecretStr | None = None
    workspace_context_seconds: int = Field(default=600, ge=30, le=3600)
    workspace_config: Path | None = None  # trusted JSON for the workspace-resolution LOGIN (0600)
    # A switch INTO a privileged (admin) workspace needs an authentication this recent (seconds).
    workspace_privileged_max_age: int = Field(default=900, ge=60, le=86400)
    # Assurance to enter a privileged workspace. 0 = freshness ONLY (a recent auth_time proves
    # recency, NOT MFA). 1 or 2 = the realm's signed `acr` must also reach that level (and be
    # fresh); a realm that emits no `acr` then refuses every privileged switch (fail closed).
    workspace_privileged_acr: int = Field(default=0, ge=0, le=2)
    # Authorized-client enforcement: a token whose `azp` is absent is refused when the client
    # allowlist is active. Only an explicit dev-environment opt-out disables it.
    keycloak_require_azp: bool = True
    database_max_overflow: int = Field(default=20, ge=0, le=400)
    # Seconds a request waits for a free pooled connection before failing (SQLAlchemy's default, 30,
    # kept). Lower it to turn a saturated pool into a fast 503 instead of a 30 s stall per thread.
    database_pool_timeout: float = Field(default=30.0, gt=0, le=300)
    # A pooled connection older than this is replaced on checkout (with pre_ping, this only caps the
    # age of a socket against server/proxy idle limits). -1 = never recycle.
    database_pool_recycle_seconds: int = Field(default=1800, ge=-1)
    # Seconds "which projects, which granted roles" is kept per (user, session). 0 = off, the
    # default: a role or assignment taken away is then gone on the very next request (A-04).
    auth_state_cache_seconds: float = Field(default=0, ge=0, le=60)
    # How many request threads one blocking dependency may hold, and how long a call waits for a
    # slot before it fails fast (audit N-02, #609). Keep each well under the 40-thread pool. The
    # defaults are what the limits were as constants, so leaving these unset changes nothing.
    bulkhead_clamd_limit: int = Field(default=8, ge=1, le=64)
    bulkhead_keycloak_admin_limit: int = Field(default=8, ge=1, le=64)
    bulkhead_keycloak_jwks_limit: int = Field(default=8, ge=1, le=64)
    bulkhead_wait_seconds: float = Field(default=0.5, ge=0.0, le=30.0)
    # The masters workbook import (E3.3) scans the upload with clamd before reading it. Unreachable
    # clamd = the import answers 503 SCAN_UNAVAILABLE; nothing is read unscanned.
    clamav_host: str = Field(default="clamav", min_length=1)
    clamav_port: int = Field(default=3310, ge=1, le=65535)
    # Per socket operation, on the request path only (the worker has its own, 60 s): under 10 s, so
    # a hung clamd cannot hold an API thread for long (audit N-02).
    clamav_timeout: float = Field(default=10.0, gt=0)
    # True when the `sbam-promptfoo` rubric grader sidecar is part of the stack (E13.6c, ADR 0024).
    # A test case may then carry an `llm_rubric` assertion; without it the assertion is refused when
    # the case is stored, so a rubric is never kept that nothing would grade (#127).
    rubric_grading: bool = False
    log_level: str = "INFO"
    # OpenTelemetry (#35): spans are exported only when the endpoint is set (Compose `obs` profile).
    otel_exporter_otlp_endpoint: AnyHttpUrl | None = None
    otel_service_name: str = Field(default="sbam-api", min_length=1)
    # LLM gateway guard (#46, E1.15-T09): the mock provider is for dev and CI only. Fail closed: an
    # unset LLM_PROVIDER counts as `mock`, so staging/production must set a real one: `bifrost`
    # (OpenRouter) or `openai` (OpenAI directly, #1082). Both go through Bifrost's sbam-* aliases.
    sbam_env: str = Field(default="development", min_length=1)
    llm_provider: Literal["mock", "bifrost", "openai"] = "mock"
    # Where the preflight page asks the gateway whether the provider key works (no key is sent:
    # Bifrost is reachable from the internal network only).
    bifrost_url: AnyHttpUrl = AnyHttpUrl("http://bifrost:8080")
    # Bifrost management API (#760): registering certified Workflow servers. A secret from the
    # environment or a Docker secret; without it nothing is registered. Rotate it by changing the
    # secret and restarting.
    bifrost_setup_token: SecretStr | None = None
    # Product analytics (E16.2): server-side PostHog events from the outbox. Unset host or key = no
    # events (a laptop without the `analytics` profile). The salt hashes user ids into distinct_ids.
    posthog_host: str | None = None  # Compose passes "" when unset: a str, not a URL
    posthog_api_key: SecretStr | None = None
    posthog_distinct_id_salt: SecretStr | None = None

    @model_validator(mode="before")
    @classmethod
    def _blank_cursor_secret_is_unset(cls, data: Any) -> Any:
        if isinstance(data, dict) and not _set(data.get("cursor_secret")):
            data = {k: v for k, v in data.items() if k != "cursor_secret"}
        return data

    @model_validator(mode="after")
    def _replicas_share_one_cursor_secret(self) -> "Settings":
        if self.sbam_api_replicas > 1 and "cursor_secret" not in self.model_fields_set:
            raise SettingsError(
                f"CURSOR_SECRET is required when SBAM_API_REPLICAS={self.sbam_api_replicas}: "
                "every replica must sign and verify list cursors with the same key."
            )
        return self

    @model_validator(mode="after")
    def _refuse_placeholder_secrets_outside_dev(self) -> "Settings":
        if deployed_env(self.sbam_env):
            secrets_by_name = {
                "STORAGE_SIGNING_KEY": self.storage_signing_key,
                "KEYCLOAK_ADMIN_CLIENT_SECRET": self.keycloak_admin_client_secret,
                "TUSD_HOOK_SECRET": self.tusd_hook_secret,
                "UPLOAD_TOKEN_KEY": self.upload_token_key,
                # The compose/.env.example placeholder is public; a deployed server that never
                # replaced it would sign (and accept) every workspace context with a key anyone can
                # read in the repo -- a tenant-isolation break, not a missing-key degrade.
                "WORKSPACE_CONTEXT_KEY": self.workspace_context_key,
            }
            bad = [n for n, v in secrets_by_name.items() if _is_placeholder(v)]
            if bad:  # names only, never values
                raise SettingsError(
                    f"{', '.join(bad)} still hold the `{PLACEHOLDER}` template value "
                    f"while SBAM_ENV={self.sbam_env}. Provision real secrets."
                )
        return self

    @model_validator(mode="after")
    def _public_upload_url_when_deployed(self) -> "Settings":
        """DIG-5: a deployed API hands every browser `TUSD_PUBLIC_URL` to upload to. A localhost
        address there sends each tester's browser to its own machine and every upload fails, so a
        deployed environment refuses to start with one (compose.deploy.yaml sets the portal's
        `/files/`). Local development keeps the localhost default."""
        if deployed_env(self.sbam_env) and loopback_host(self.tusd_public_url):
            raise SettingsError(
                f"TUSD_PUBLIC_URL points at this machine (localhost or a loopback address) while "
                f"SBAM_ENV={self.sbam_env}. Set it to the portal's public upload address, e.g. "
                "https://<portal host>/files/."
            )
        return self

    @model_validator(mode="after")
    def _s3_encrypted_when_deployed(self) -> "Settings":
        """Objects at rest are encrypted by S3 itself in a deployed environment (audit R4)."""
        if self.storage_backend == "s3" and deployed_env(self.sbam_env) and self.s3_sse == "none":
            raise SettingsError("S3_SSE=none is not allowed in a deployed environment")
        return self

    @model_validator(mode="after")
    def _admin_approval_not_disabled_when_deployed(self) -> "Settings":
        """SF-13: a deployed environment may not silently disable mandatory admin approval. `off` is
        a
        development-only compatibility exception; deployed environments use `auto` (enforced) or
        `on`, so a config override cannot turn the control off in production."""
        if self.require_admin_approval == "off" and deployed_env(self.sbam_env):
            raise SettingsError(
                "REQUIRE_ADMIN_APPROVAL=off is not allowed in a deployed environment "
                "(admin creation must stay behind the approval flow); use `auto` or `on`."
            )
        return self

    @model_validator(mode="after")
    def _routing_required_when_deployed(self) -> "Settings":
        """Per-tenant fixed-LOGIN routing (RLS barrier) is mandatory in a deployed environment
        (owner
        decision 2026-12-13, A3). `off` is the legacy shared-engine path and `shadow` still serves
        requests from it, so neither may run deployed; there is no override. Development and CI
        keep `off` (dev-only compatibility).
        """
        if self.db_routing != "on" and deployed_env(self.sbam_env):
            raise SettingsError(
                f"DB_ROUTING={self.db_routing} is not allowed in a deployed environment "
                "(SBAM_ENV is deployed): per-tenant database routing must be `on`."
            )
        return self

    @model_validator(mode="after")
    def _disabled_features_are_known(self) -> "Settings":
        from sbam_api.core.features import parse_disabled

        try:
            parse_disabled(self.disabled_features)
        except ValueError as exc:
            raise SettingsError(str(exc)) from None
        return self

    @model_validator(mode="after")
    def _joined_commands_required_when_deployed(self) -> "Settings":
        """Every migrated writer route runs ONLY through the joined command in a deployed
        environment
        (owner decision 2026-12-14): `off` keeps the legacy mutating branches reachable, so it may
        not run deployed. The joined runtime itself refuses to start without fixed-LOGIN routing
        and the recovery lease. There is no override.
        """
        if self.joined_commands != "required" and deployed_env(self.sbam_env):
            raise SettingsError(
                f"JOINED_COMMANDS={self.joined_commands} is not allowed in a deployed environment "
                "(SBAM_ENV is deployed): joined customer commands must be `required`."
            )
        return self

    @model_validator(mode="after")
    def _database_tls_when_deployed(self) -> "Settings":
        """Credentials and tenant rows must not cross the network in clear (audit R3)."""
        from sbam_api.db.transport_security import tls_problem, tls_required

        try:
            needed = tls_required(self.db_tls, deployed_env(self.sbam_env))
        except ValueError as exc:
            raise SettingsError(str(exc)) from None
        if needed and (problem := tls_problem(self.database_url)):
            raise SettingsError(problem)  # a reason, never the URL
        return self

    @model_validator(mode="after")
    def _secrets_keys_usable(self) -> "Settings":
        """Outside development the keyring is required; wherever it is set it must be usable (32
        bytes each, exactly one active key) and outside development not the development key."""
        deployed = deployed_env(self.sbam_env)
        if not _set(self.secrets_keys):
            if deployed:
                raise SettingsError(f"SECRETS_KEYS is required when SBAM_ENV={self.sbam_env}.")
            return self
        try:
            KeyRing.parse(
                self.secrets_keys.get_secret_value() if self.secrets_keys else "",
                allow_placeholder=not deployed,
            )
        except SecretsKeyError as exc:  # names a key id or a position, never key material
            raise SettingsError(str(exc)) from None
        return self

    def upload_token_secret(self) -> str | None:
        """The key that signs and verifies upload tokens; None = uploads are off (503)."""
        key = self.upload_token_key or self.tusd_hook_secret  # the fallback is dev-only (validator)
        return key.get_secret_value() if key else None

    @model_validator(mode="after")
    def _refuse_mock_provider_outside_dev(self) -> "Settings":
        if self.llm_provider == "mock" and deployed_env(self.sbam_env):
            raise SettingsError(
                f"LLM_PROVIDER=mock is forbidden when SBAM_ENV={self.sbam_env}. "
                "Set LLM_PROVIDER=bifrost or LLM_PROVIDER=openai."
            )
        posthog_problem(
            self.sbam_env, self.posthog_host, self.posthog_api_key, self.posthog_distinct_id_salt
        )
        return self

    @model_validator(mode="after")
    def _require_separate_upload_token_key_when_deployed(self) -> "Settings":
        if not deployed_env(self.sbam_env):
            return self
        if not _set(self.upload_token_key):
            raise SettingsError(
                f"UPLOAD_TOKEN_KEY is required when SBAM_ENV={self.sbam_env} "
                "(it must differ from TUSD_HOOK_SECRET)."
            )
        if (
            self.upload_token_key
            and self.tusd_hook_secret
            and (
                self.upload_token_key.get_secret_value() == self.tusd_hook_secret.get_secret_value()
            )
        ):
            raise SettingsError("UPLOAD_TOKEN_KEY must differ from TUSD_HOOK_SECRET.")
        return self


def _set(value: object) -> bool:
    """A setting holds something: an empty string or an empty secret counts as unset."""
    if isinstance(value, SecretStr):
        value = value.get_secret_value()
    return bool(str(value).strip()) if value is not None else False


def _is_placeholder(value: object) -> bool:
    if isinstance(value, SecretStr):
        value = value.get_secret_value()
    return isinstance(value, str) and PLACEHOLDER in value.lower()


def posthog_problem(env: str, host: object, key: object, salt: SecretStr | None) -> None:
    """Fail fast when PostHog would send outside development without a salt (raw ids at risk)."""
    if _set(host) and _set(key) and deployed_env(env) and not _set(salt):
        raise SettingsError(
            f"POSTHOG_DISTINCT_ID_SALT is required when PostHog is on and SBAM_ENV={env}."
        )


def jwks_url(settings: Settings) -> str:
    if settings.keycloak_jwks_url:
        return str(settings.keycloak_jwks_url)
    return f"{str(settings.keycloak_issuer).rstrip('/')}/protocol/openid-connect/certs"


def keycloak_realm_url(settings: Settings) -> str:
    return str(settings.keycloak_internal_url or settings.keycloak_issuer).rstrip("/")


def admin_approval_required(settings: Settings) -> bool:
    """SF-13: whether the admin role is granted only through the approval flow. `on` always, `auto`
    whenever SBAM_ENV is a deployed environment (secure-by-default in production), `off` never."""
    mode = settings.require_admin_approval
    return mode == "on" or (mode == "auto" and deployed_env(settings.sbam_env))


def load_settings(**overrides: Any) -> Settings:
    """Build settings from env (+ `.env`); overrides win. Raises `SettingsError` on any problem."""
    try:
        return Settings(**overrides)
    except ValidationError as exc:
        names = sorted({str(err["loc"][0]).upper() for err in exc.errors() if err["loc"]})
        raise SettingsError(
            f"Missing or invalid settings: {', '.join(names)}. "
            "Set them in the environment or server/.env."
        ) from None
