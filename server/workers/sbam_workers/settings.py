"""Worker settings from env (Compose passes them one by one, never an env_file; ADR 0001)."""

import json
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sbam_api.core.settings import deployed_env, posthog_problem
from sbam_contracts.sandbox import SandboxMode


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    temporal_host: str = Field(pattern=r"^[^:\s]+:\d+$", description="host:port")
    temporal_namespace: str = Field(default="sbam", min_length=1)
    database_url: str = Field(min_length=1)  # the run mirror (temporal_runs)
    # The mirror engine's pool (legacy `db_routing=off` only; routed pools have their own budget).
    # The defaults are SQLAlchemy's own (5 + 10, 30 s), so leaving these unset changes nothing;
    # the recycle only retires a socket that is already 30 min old (pre_ping guards the rest).
    # One worker process holds at most pool_size + max_overflow sockets: see the connection budget.
    database_pool_size: int = Field(default=5, ge=1, le=64)
    database_max_overflow: int = Field(default=10, ge=0, le=64)
    database_pool_timeout: float = Field(default=30.0, gt=0, le=300)
    database_pool_recycle_seconds: int = Field(default=1800, ge=-1)
    # Threads that run the sync (database) activities, and the most activities a queue's Temporal
    # worker runs at once. None = the thread count, so a started activity never waits for a thread
    # while its heartbeat/timeout clock runs. It also caps async activities (LLM waits); raise it
    # to let those overlap more.
    activity_threads: int = Field(default=16, ge=1, le=256)
    activity_max_concurrent: int | None = Field(default=None, ge=1, le=1000)
    log_level: str = "INFO"
    # Fixed-LOGIN routing for background work: `on` = every session is the activity tenant's own JOB
    # principal (no legacy engine, no fallback, tenantless access refused). `shadow` is API-only.
    db_routing: Literal["off", "on"] = "off"
    db_routing_config: Path | None = None
    # The deployment controller's owner-only recovery lease (the API reads the same file): every
    # job grant is stamped with it and every activity is judged against it (recovery-fence
    # contract). Required when db_routing=on (fail closed).
    recovery_lease_path: Path | None = None
    platform_jobs_config: Path | None = None  # trusted JSON for the platform-job LOGIN
    workspace_config: Path | None = None  # trusted JSON for the workspace-resolution LOGIN
    db_routing_connection_budget: int = Field(default=8, ge=1, le=32)
    db_routing_pool_size: int = Field(default=1, ge=1, le=4)
    db_routing_idle_seconds: float = Field(default=120.0, gt=0)
    otel_exporter_otlp_endpoint: AnyHttpUrl | None = None
    otel_service_name: str = Field(default="sbam-worker", min_length=1)
    heartbeat_file: str = "/tmp/sbam/heartbeat"  # noqa: S108 - read by the image healthcheck
    heartbeat_seconds: float = Field(default=10.0, gt=0)
    # Storage (#62): only the ingest worker mounts it. Same switch as the API.
    storage_backend: Literal["local", "s3"] = "local"
    storage_root: Path | None = None
    s3_bucket: str | None = None
    s3_endpoint_url: AnyHttpUrl | None = None
    # Keycloak events into the audit log (A-18b): only the ingest worker is given the secret.
    # Without it the import does nothing. The URL is the realm inside the network, like the API's.
    keycloak_internal_url: AnyHttpUrl | None = None
    keycloak_admin_client_id: str = Field(default="sbam-api-admin", min_length=1)
    keycloak_admin_client_secret: SecretStr | None = None
    # ClamAV (#62): clamd on the internal network; scans are refused when its signatures are older.
    clamav_host: str = Field(default="clamav", min_length=1)
    clamav_port: int = Field(default=3310, ge=1, le=65535)
    clamav_timeout_seconds: float = Field(default=60.0, gt=0)
    # ClamAV publishes one database a day (about 06:25 UTC) and freshclam checks every 2 h, so a
    # 24 h limit would refuse scans for a few hours on most days (#62).
    clamav_max_signature_age_hours: float = Field(default=48.0, gt=0)
    # Static gate (E12.4b): a shared directory the `sbam-toolchain` container watches. Empty runs
    # Ruff, MyPy and Bandit as child processes of the worker (laptops, tests).
    toolchain_jobs_dir: str = ""
    toolchain_timeout_seconds: float = Field(default=300.0, gt=0)
    # Workflow UI bundle compile (the `sbam-ui-builder` container): a shared job directory it
    # watches. Empty leaves the bundle as source (the Staging preview then has nothing to show).
    ui_build_jobs_dir: str = ""
    ui_build_timeout_seconds: float = Field(default=300.0, gt=0)
    # Rubric grading (E13.6c): a shared directory the `sbam-promptfoo` container watches. Empty
    # means no grader, so a suite with an `llm-rubric` case blocks testing, never gets scored.
    promptfoo_jobs_dir: str = ""
    promptfoo_timeout_seconds: float = Field(default=300.0, gt=0)
    # LLM layer (E6.1): every call goes through Bifrost with an `sbam-*` alias. Defaults match
    # Compose.
    bifrost_url: AnyHttpUrl = AnyHttpUrl("http://bifrost:8080")
    # What Bifrost's mounted config routes to (#1082). Only `mock` reads the request `metadata` (it
    # finds recorded answers by prompt_id); a real provider gets none, because OpenAI refuses a
    # request with `metadata` unless it stores the prompt and answer (`store`), which SBAM never
    # asks for.
    llm_provider: Literal["mock", "bifrost", "openai"] = "mock"
    # How a parsed document's relevance to the goal is scored (#1016, ADR 0046): `llm` (#802, the
    # model reads the start of the document) or `embedding` (best-chunk cosine to the goal over the
    # whole document, with evidence). `llm` is the default; switching back is the rollback.
    relevance_method: Literal["llm", "embedding"] = "llm"
    # Registering a committed Workflow in Bifrost's registry (#766); without it Commit stops there.
    bifrost_setup_token: SecretStr | None = None
    llm_timeout_seconds: float = Field(default=120.0, gt=0)
    llm_max_context_tokens: int = Field(default=200_000, ge=1000)
    # The most document tokens one SOW or ISATVON prompt carries (cost and window cap). Over it the
    # bundle is ranked per section, with every document kept in. Default: gpt-4o's 128k window less
    # the reserve, with room to spare. 0 turns the cap off (only `llm_max_context_tokens` applies).
    sow_context_max_tokens: int = Field(default=80_000, ge=0)
    # #884: `single` = one call over the whole bundle; `map_reduce` = one cached digest call per
    # document, then one call over the digests (an unchanged document is a derivative-cache hit);
    # `staged` = the one call, then one call per module that writes its features in full.
    sow_generation_mode: Literal["single", "map_reduce", "staged"] = "single"
    # Cost control. Identical input (same prompt, schema, documents, alias) is answered from
    # `llm_derivatives` for the whole tenant instead of being billed again. The budgets are opt-in
    # (C-41: no limit by default): once the recorded spend of a project or tenant reaches one, the
    # next model call is refused (non-retryable) until an admin raises it. Cache hits cost nothing.
    llm_derivative_cache: bool = True
    # What a call reserves against the USD budgets (#419) when this exact input has no recorded
    # cost yet; else the cost it had last time. Only used while a USD budget is set.
    llm_reserve_default_usd: Decimal = Field(default=Decimal("0.10"), ge=0, allow_inf_nan=False)
    # Concurrent identical calls (#419): one asks the model, the others wait for its answer. The
    # holder's lease is extended while it works; a holder that dies loses it after this long.
    llm_inflight_lease_seconds: float = Field(default=300, gt=0)
    llm_inflight_poll_seconds: float = Field(default=2, gt=0)
    # A waiter gives up after this long and asks the model itself, without a claim (logged).
    llm_inflight_max_wait_seconds: float = Field(default=900, ge=0)
    # A cached answer unused for this many days is deleted by the daily sweep (#497); 0 keeps them.
    llm_derivative_ttl_days: int = Field(default=90, ge=0)
    # Outbox retention (ADR 0048): a delivered (SENT) row older than this many days is hard-deleted
    # by the daily identity housekeeping sweep; a terminally failed (DEAD) one after the second
    # period. Never a held, pending, sending or retrying row. Count-only audit evidence is kept.
    sbam_outbox_retention_days: int = Field(default=30, ge=1)
    sbam_outbox_failed_retention_days: int = Field(default=90, ge=1)
    # `allow_inf_nan=False`: NaN would make every comparison false (a budget that never trips) and
    # Infinity is a limit that never trips; both are refused at start. Compose passes "" when unset.
    llm_project_budget_usd: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    llm_tenant_budget_usd: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    # One build's own cap (#926): the model spend recorded under one build workflow id
    # (`build-<sub_skill>-<n>`: code, corrections, tests, review) may not pass it. The next model
    # call of that build is refused (`BudgetExceeded`), which parks the Sub-Skill in
    # NEEDS_FDE_REVIEW with a precise reason. Opt-in like the others; "" means no cap.
    llm_build_budget_usd: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    # What a call costs when Bifrost reports none (a model its catalogue has no price for): USD per
    # million tokens, per alias, as JSON: {"sbam-sow": {"in": 2.5, "out": 10}}. Only read while a
    # budget is set. Without an entry such a call is refused from then on (`BudgetCostUnknown`).
    # NoDecode: the env value is parsed below, so Compose's empty "" means unset, not a JSON error.
    llm_price_usd_per_mtok: Annotated[dict[str, dict[str, Decimal]], NoDecode] = Field(
        default_factory=dict
    )
    # Hard-cap admission through bam_finance.reserve_v1/transition_v1 (financial_reservations), a
    # separate, stricter gate from the USD budgets above: real, race-free overspend enforcement
    # (F4), under an independent ledger. Off by default; this slice only ever admits then
    # unconditionally releases (no claim/publish — see finance-authority-contract.md §10's and the
    # price-binding precondition flagged alongside it). Both this flag and the account id must be
    # explicitly set for anything to happen — code-complete, not activated: flipping this to true,
    # or setting a real account id, outside a reviewed activation step is a security-boundary
    # decision for the owner, not this setting's default.
    finance_gateway_enabled: bool = False
    # The `financial_accounts` row admitted dispatches hold against. None (the default) means the
    # gateway is never constructed regardless of `finance_gateway_enabled` — never set to a real
    # account id anywhere this could reach a live environment without that explicit go-ahead.
    finance_account_id: uuid.UUID | None = None
    # Transport errors, 5xx and 429s are tried this many times inside the wrapper, then surface as a
    # retryable `LlmTransportError` (the Temporal retry policy takes over).
    llm_transport_attempts: int = Field(default=3, ge=1, le=10)
    # Aliases answered by the Claude Code CLI sidecar instead of Bifrost, comma separated (local
    # agent mode only; needs AGENT_RUNNER_URL and AGENT_RUNNER_SECRET). Empty: every alias uses
    # Bifrost, as before. Compose passes "" when unset.
    llm_cli_aliases: str = ""
    llm_backoff_seconds: float = Field(default=1.0, ge=0)
    # Langfuse (E6.1): traces over its REST API. Unset keys = no export; the trace id is still made.
    # One project per environment (E16.2), checked before polling by `llm.preflight`.
    langfuse_host: str | None = None  # Compose passes "" when unset: a str, not a URL
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    # Redaction policy: prompts and answers hold client documents, so they are exported only as
    # sizes and hashes unless this is switched on (development).
    langfuse_log_content: bool = False
    # Sandbox (E13.2, ADR 0023). The mode comes from here and from nowhere else: no API or UI field
    # can pick it. Unset means no sandbox is configured, and `run_sandbox_tests` then ends as an
    # infrastructure error (retried, then TESTING_BLOCKED), never as a pass. CUBESANDBOX needs the
    # CUBE_* host settings and egress evidence (a file or a URL); LOCAL_DOCKER_NONCERT needs the
    # agent's.
    # Compose passes "" when unset, which every field below reads as unset.
    sandbox_mode: SandboxMode | None = None
    cube_api_url: str | None = None  # CubeAPI :3000 (control plane)
    cube_api_key: SecretStr | None = None
    cube_proxy_node_ip: str | None = None  # CubeProxy (data plane: exec, files)
    cube_proxy_port_http: int = Field(default=80, ge=1, le=65535)
    cube_sandbox_domain: str = Field(default="cube.app", min_length=1)
    # A template channel (1-12 lowercase letters/digits): the alias becomes
    # sbam-rt-<channel>-<hex>, so a build of the same runtime digest with other harness or
    # worker code (a developer's branch) never takes hosted BAM's alias.
    sandbox_template_channel: str | None = None
    # JSONL of `EgressEvent`s written by the host collector (compose/sandbox-host), one per attempt
    sandbox_egress_log_path: str | None = None
    # Or, when the collector runs on another host (CubeSandbox in a laptop VM, say): its read-only
    # HTTP endpoint `GET <url>/egress/<vm_id>` with a bearer token. One of the two is required.
    sandbox_egress_url: str | None = None
    sandbox_egress_token: SecretStr | None = None
    sandbox_agent_url: str | None = None  # the local-docker agent
    sandbox_agent_token: SecretStr | None = None
    # The mock API (E13.5): tools under test reach it by name; the worker controls it by token.
    mock_api_url: str | None = None
    mock_api_ip: str | None = None  # the address the sandbox may reach (a dedicated one)
    mock_control_token: SecretStr | None = None
    # A VM older than its own timeout plus this is an orphan, and the reaper destroys it
    sandbox_reaper_grace_seconds: int = Field(default=300, ge=60)
    # SCHEMA_SQL gate (E9.4): the isolated `schema-check` PostgreSQL the build worker applies each
    # Workflow's schema.sql to, in a throwaway database. Never SBAM's own database (refused).
    schema_check_dsn: SecretStr | None = None
    # Workflow server image (#867): `docker` builds it with the docker client against the daemon
    # DOCKER_HOST names (a build host: the worker holds no socket by default); `none` records
    # BUILDER_DISABLED and the pipeline goes on.
    image_builder: Literal["none", "docker"] = "none"
    image_build_timeout_seconds: int = Field(default=900, ge=60, le=3600)
    # Staging runtime (#765, ADR 0036): `docker` starts the committed workflow's container by its
    # certified digest on the Docker host DOCKER_HOST names (the host that built the image); `none`
    # answers PENDING_RUNTIME and Commit still completes. Containers join an internal network and
    # leave only through the egress proxy; with no proxy they have no outside access at all.
    staging_runtime: Literal["none", "docker"] = "none"
    staging_docker_timeout_seconds: int = Field(default=120, ge=10, le=900)
    staging_ready_timeout_seconds: int = Field(default=60, ge=0, le=600)  # wait for the server
    staging_network: str = Field(default="sbam-staging", min_length=1)
    staging_egress_proxy_url: str | None = None  # `http://host:port` on the Staging network
    staging_egress_policy_dir: str | None = None  # where the proxy reads each allowlist
    # The master keyring (ADR 0030), only to inject a project's secrets at a Staging start.
    secrets_keys: SecretStr | None = None
    # Environment and product analytics (E16.2): every worker dispatches the outbox, so each one
    # sends the PostHog events of the rows it dispatches. Same checks as sbam-api.
    sbam_env: str = Field(default="development", min_length=1)
    posthog_host: str | None = None  # Compose passes "" when unset: a str, not a URL
    posthog_api_key: SecretStr | None = None
    posthog_distinct_id_salt: SecretStr | None = None

    @field_validator(
        "sandbox_mode",
        "cube_api_url",
        "cube_api_key",
        "cube_proxy_node_ip",
        "sandbox_template_channel",
        "sandbox_egress_log_path",
        "sandbox_egress_url",
        "sandbox_egress_token",
        "sandbox_agent_url",
        "sandbox_agent_token",
        "mock_api_url",
        "mock_api_ip",
        "mock_control_token",
        "staging_egress_proxy_url",
        "staging_egress_policy_dir",
        "secrets_keys",
        mode="before",
    )
    @classmethod
    def _empty_sandbox_value_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("activity_max_concurrent", mode="before")
    @classmethod
    def _empty_concurrency_is_the_thread_count(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @property
    def activity_concurrency(self) -> int:
        """Activities one queue's worker runs at once (the Temporal `max_concurrent_activities`)."""
        return self.activity_max_concurrent or self.activity_threads

    @field_validator(
        "llm_project_budget_usd",
        "llm_tenant_budget_usd",
        "llm_build_budget_usd",
        "sow_context_max_tokens",
        mode="before",
    )
    @classmethod
    def _empty_budget_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("sow_context_max_tokens", mode="before")
    @classmethod
    def _empty_cap_is_the_default(cls, value: object) -> object:
        return 80_000 if isinstance(value, str) and not value.strip() else value

    @field_validator("llm_price_usd_per_mtok", mode="before")
    @classmethod
    def _prices_from_json(cls, value: Any) -> Any:
        if isinstance(value, str):
            try:
                return json.loads(value) if value.strip() else {}
            except ValueError:
                raise ValueError('must be a JSON object: {"alias": {"in": 1, "out": 2}}') from None
        return value

    @field_validator("llm_price_usd_per_mtok")
    @classmethod
    def _prices_are_plain_numbers(
        cls, value: dict[str, dict[str, Decimal]]
    ) -> dict[str, dict[str, Decimal]]:
        for alias, price in value.items():
            if set(price) != {"in", "out"}:
                raise ValueError(f"{alias}: give exactly 'in' and 'out' (USD per million tokens)")
            for side, usd in price.items():
                if not usd.is_finite() or usd < 0:
                    raise ValueError(f"{alias}.{side}: must be a finite number of USD, 0 or more")
        return value

    @model_validator(mode="after")
    def _routing_required_when_deployed(self) -> "WorkerSettings":
        """A3 on the worker side: a deployed worker must run on per-tenant JOB principals. Without
        routing every Bar-2 activity would run unfenced (no run grant, no recovery fence). No
        override; dev/test keep `off`.
        """
        if self.db_routing != "on" and deployed_env(self.sbam_env):
            raise ValueError(
                "DB_ROUTING must be `on` in a deployed environment (SBAM_ENV is deployed)"
            )
        return self

    @model_validator(mode="after")
    def _posthog_needs_a_salt(self) -> "WorkerSettings":
        posthog_problem(
            self.sbam_env, self.posthog_host, self.posthog_api_key, self.posthog_distinct_id_salt
        )
        return self
