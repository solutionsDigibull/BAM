"""Deny-first relation/ownership/purpose catalogue for the D05 privilege plan.

Static data and pure functions only: no connection, no grant, no policy, no startup wiring.
Every live `sbam` table is classified here with the scope columns the reviewed model actually
declares. Nothing is raw-accessible to a generic tenant LOGIN: this catalogue states only which
reviewed *exposures* (scoped view / guarded routine) a principal purpose may ever receive, and
which independent gates must exist first. Tenant RLS (`bam_fixed_scope`) is one gate; it is
never actor, project, recipient or private authorization. An unknown relation is refused.

Frozen prototype relations (metering/expense/placement) are listed ONLY so they stay refused;
they are not live BAM tables and never become grantable by being named here.
"""

from dataclasses import dataclass
from enum import StrEnum

from sbam_api.tenancy.principal_sessions import PrincipalPurpose

SCHEMA = "sbam"


class Classification(StrEnum):
    PLATFORM_CATALOG = "platform_catalog"
    TENANT_DOMAIN = "tenant_domain"
    PRIVATE_ACTOR = "private_actor"
    SECURITY_AUTHORITY = "security_authority"
    AUDIT = "audit"
    DERIVATIVE = "derivative"


class Gate(StrEnum):
    """Independent prerequisites; satisfying one never implies another."""

    TENANT_BARRIER = "tenant_barrier"  # ENABLE+FORCE RLS + fixed restrictive scope policy
    PROJECT_AUTHORIZATION = "project_authorization"  # current project grant, joined command
    ACTOR_CONTRACT = "actor_contract"  # trusted actor/recipient/private-owner contract
    PLATFORM_SERVICE = "platform_service"  # reviewed publisher/operator, never tenant login
    SECURITY_AUTHORITY = "security_authority"  # guarded authority procedure, owner review
    REDACTION_CONTRACT = "redaction_contract"  # owner-reviewed redacted exposure contract


class Exposure(StrEnum):
    VIEW = "view"
    ROUTINE = "routine"


_TENANT = frozenset({PrincipalPurpose.READ, PrincipalPurpose.JOB, PrincipalPurpose.COMMAND})
_PRIVATE = frozenset({PrincipalPurpose.PRIVATE})
_NONE: frozenset[PrincipalPurpose] = frozenset()

# Purposes that may ever receive a reviewed exposure, by classification. Private/actor classes
# never reach generic read/job credentials; security authority has none until owner review.
PURPOSES: dict[Classification, frozenset[PrincipalPurpose]] = {
    Classification.PLATFORM_CATALOG: _TENANT,
    Classification.TENANT_DOMAIN: _TENANT,
    Classification.PRIVATE_ACTOR: _PRIVATE,
    Classification.SECURITY_AUTHORITY: _NONE,
    Classification.AUDIT: frozenset({PrincipalPurpose.READ}),
    Classification.DERIVATIVE: frozenset({PrincipalPurpose.JOB, PrincipalPurpose.COMMAND}),
}

_GATES: dict[Classification, tuple[Gate, ...]] = {
    Classification.PLATFORM_CATALOG: (Gate.PLATFORM_SERVICE,),
    Classification.TENANT_DOMAIN: (Gate.TENANT_BARRIER,),
    Classification.PRIVATE_ACTOR: (Gate.TENANT_BARRIER, Gate.ACTOR_CONTRACT),
    Classification.SECURITY_AUTHORITY: (Gate.SECURITY_AUTHORITY,),
    Classification.AUDIT: (Gate.TENANT_BARRIER,),
    Classification.DERIVATIVE: (Gate.TENANT_BARRIER,),
}


class UnclassifiedRelationError(LookupError):
    """Fail closed: unknown, prototype or non-`sbam` relations have no allowed access."""


@dataclass(frozen=True, slots=True)
class RelationPolicy:
    table: str
    classification: Classification
    tenant_locator: str | None  # UUID scope column; None => no tenant barrier is possible
    project_locator: str | None = None
    actor_locator: str | None = None  # private owner / recipient column
    redacted: bool = False  # may hold actor/private payloads: tenant-only exposure refused
    schema: str = SCHEMA

    @property
    def gates(self) -> tuple[Gate, ...]:
        extra: list[Gate] = []
        if self.project_locator is not None:
            extra.append(Gate.PROJECT_AUTHORIZATION)
        if (
            self.actor_locator is not None
            and Gate.ACTOR_CONTRACT not in _GATES[self.classification]
        ):
            extra.append(Gate.ACTOR_CONTRACT)
        if self.redacted:
            extra.append(Gate.REDACTION_CONTRACT)
        if self.tenant_locator is None and Gate.TENANT_BARRIER in _GATES[self.classification]:
            raise ValueError("barrier gate requires a tenant locator")
        return _GATES[self.classification] + tuple(extra)

    @property
    def barrier_capable(self) -> bool:
        return self.tenant_locator is not None

    @property
    def allowed_purposes(self) -> frozenset[PrincipalPurpose]:
        return PURPOSES[self.classification]


def _p(
    table: str,
    cls: Classification,
    tenant: str | None = "tenant_id",
    project: str | None = None,
    actor: str | None = None,
    redacted: bool = False,
) -> RelationPolicy:
    return RelationPolicy(table, cls, tenant, project, actor, redacted=redacted)


_D, _P, _S = (
    Classification.TENANT_DOMAIN,
    Classification.PRIVATE_ACTOR,
    Classification.SECURITY_AUTHORITY,
)
_PC, _A, _DV = Classification.PLATFORM_CATALOG, Classification.AUDIT, Classification.DERIVATIVE
_PRJ = "project_id"

_PROJECT_DOMAIN = (
    "artifacts certifications code_attempts document_versions documents gate_results "
    "knowledge_sources knowledge_versions llm_budget_reservations llm_calls macro_skills "
    "master_snapshots project_token_caps registered_workflows sandbox_runs sow_exports "
    "sow_impacts sow_versions sows sub_skill_edits sub_skill_manifests sub_skills "
    "temporal_runs test_cases test_datasets test_runs workflow_manifests workflow_schemas "
    "workflow_versions workflows"
).split()
_TENANT_DOMAIN_ONLY = (
    "master_entry_versions master_lists tenant_licenses tenant_srim_defaults tenant_system_settings"
).split()
# Nullable project column: NULL never means "all projects" and never a wildcard tenant row.
_TENANT_OR_PROJECT = "master_documents master_entries rule_settings".split()

# Metering/pricing/expense foundations (migrations 0087-0089), integrated and DISABLED: immutable
# financial ledgers with ZERO generic tenant exposure (finance roles/producers only, M10). Tenant
# locators exist only where the column does (nullable: unattributed provider usage is typed).
_FIN: tuple[RelationPolicy, ...] = (
    _p("metering_producers", _S, tenant=None),
    _p("usage_observations", _S),
    _p("usage_conflicts", _S, tenant=None),
    _p("metering_outbox", _S, tenant=None),
    _p("financial_accounts", _S, tenant=None),
    _p("usage_price_versions", _S, tenant=None),
    _p("dispatch_price_bindings", _S),
    _p("producer_financial_bindings", _S, tenant=None),
    _p("expense_events", _S),
    _p("expense_postings", _S, tenant=None),
    _p("expense_conflicts", _S, tenant=None),
    _p("expense_outbox", _S, tenant=None),
    _p("expense_receipts", _S, tenant=None),
    # Consumer inbox (0093): durable same-transaction receipts + conflict quarantine, owner-only.
    _p("consumer_receipts", _S),
    _p("consumer_conflicts", _S),
    # Financial reservations (0094): owner-only, disabled; no tenant exposure of any kind.
    _p("financial_budgets", _S, tenant=None),
    _p("financial_budget_events", _S, tenant=None),
    _p("financial_reservations", _S),
    # Disabled0096 global finance evidence: no generic tenant or worker exposure.
    _p("financial_verifier_enrollments", _S, tenant=None),
    _p("financial_terminal_resolutions", _S, tenant=None),
    _p("financial_resolution_effects", _S, tenant=None),
    _p("financial_resolution_attempts", _S, tenant=None),
    _p("financial_resolution_conflicts", _S, tenant=None),
    _p("financial_resolution_outbox", _S, tenant=None),
    # Disabled0095: durable backend/attempt/quota evidence, never generic SQL authority.
    _p("account_admission_modes", _S, tenant=None),
    _p("admission_policy_snapshots", _S, project=_PRJ),
    _p("admission_invocations", _S, project=_PRJ, actor="user_id"),
    _p("admission_attempts", _S, project=_PRJ),
    _p("admission_attempt_events", _S, project=_PRJ),
    _p("scoped_quota_reservations", _S, project=_PRJ),
    _p("scoped_quota_events", _S, project=_PRJ),
)


_ENTRIES: tuple[RelationPolicy, ...] = (
    *_FIN,
    *(_p(t, _D, project=_PRJ) for t in _PROJECT_DOMAIN),
    *(_p(t, _D) for t in _TENANT_DOMAIN_ONLY),
    # A project's own identity is its `id`; project authorization still gates it.
    _p("projects", _D, project="id"),
    # Outbox rows may carry recipient payloads: exposure needs a redaction contract.
    _p("notification_outbox", _D, redacted=True),
    *(_p(t, _D, project=_PRJ) for t in _TENANT_OR_PROJECT),
    _p("upload_reservations", _D, project=_PRJ, actor="user_id"),
    # Encrypted PII/secret mappings: no generic exposure; worker access stays project-scoped.
    _p("vault_entries", _S, project=_PRJ),
    # Private actor/recipient content and secret delivery state.
    _p("assistant_threads", _P, project=_PRJ, actor="user_id"),
    _p("notifications", _P, project=_PRJ, actor="user_id"),
    _p("project_connections", _P, project=_PRJ),
    _p("email_outbox", _P),
    _p("invitations", _P),
    # Security authority: grants, sessions, identity; no generic exposure until owner review.
    _p("account_approvals", _S),
    _p("identity_provisioning_operations", _S),
    _p("users", _S),
    # Tenant email-domain policy (0120): written/read only by guarded routines, no generic exposure.
    _p("tenant_email_policy", _S),
    _p("tenant_email_domain", _S),
    # Read-only platform catalog: the direct path reads the denylist. Domain and reason are visible
    # to every tenant principal, so `reason` must stay generic (ASSUMPTION, reviewer to confirm).
    _p("platform_email_policy", _PC, tenant=None),
    _p("project_members", _S, project=_PRJ, actor="user_id"),
    # JOB authority (0106): run grant + per-activity journal; written only by bam_auth routines.
    _p("job_run_grants", _S, project=_PRJ, actor="origin_user_id"),
    _p("job_operations", _S),
    _p("job_run_lineage", _S),
    _p("tenants", _S, tenant="id"),
    # Super-admin route allow-list (0123, ADR 0049): empty by default, fail closed; sbam_app is
    # SELECT-only, the API cannot grant itself a row.
    _p("super_admin_grants", _S, tenant=None),
    _p("rate_windows", _S, tenant=None),
    _p("revoked_sessions", _S, tenant=None),
    # Immutable audit: nullable tenant_id is an explicit platform branch, not a wildcard.
    _p("audit_log", _A, redacted=True),
    # Rebuildable derivatives and caches; generation/model/source scoped service only.
    _p("embedding_cache", _DV, project=_PRJ, redacted=True),
    _p("llm_derivatives", _DV, project=_PRJ, redacted=True),
    _p("llm_inflight", _DV, redacted=True),
    _p("llm_derivative_sources", _DV, project=_PRJ, redacted=True),
    _p("llm_source_epochs", _DV, project=_PRJ, redacted=True),
    # Platform catalogs: published safe fields only, written by a reviewed publisher.
    _p("filetype_row_versions", _PC, tenant=None),
    _p("job_spawn_policy", _PC, tenant=None),
    _p("job_system_scopes", _PC, tenant=None),
    _p("runtime_registries", _PC, tenant=None),
    _p("runtime_registry_packages", _PC, tenant=None),
)

CATALOG: dict[str, RelationPolicy] = {e.table: e for e in _ENTRIES}
if len(CATALOG) != len(_ENTRIES):  # pragma: no cover - import-time self check
    raise RuntimeError("duplicate catalogue relation")

# Proposed, NOT deployed: relations added by the auth owner's revision
# 0085_customer_session_authority (commit a2459c50, down 0084). They are classified here so the
# catalogue stays coherent once that revision's models are integrated, but they are live only
# when the models are actually discovered: `coverage_gaps` requires all-or-none and never lets
# them satisfy coverage for a tree that lacks them. All are security authority with ZERO generic
# exposure; a tenant locator is declared only where the column exists (global rows carry none).
_SA = Classification.SECURITY_AUTHORITY
_AUTH_0085: tuple[RelationPolicy, ...] = (
    _p("customer_security_epochs", _SA, actor="actor_id"),
    _p("customer_session_admissions", _SA, actor="actor_id"),
    _p("customer_session_challenges", _SA, actor="actor_id"),
    _p("customer_session_leases", _SA, project=_PRJ, actor="actor_id"),
    _p("customer_session_operations", _SA, actor="actor_id"),
    _p("tenant_principal_bindings", _SA, actor="user_id"),
    _p("global_principals", _SA, tenant=None),
    _p("global_security_operations", _SA, tenant=None),
    _p("global_session_families", _SA, tenant=None),
    _p("identity_issuers", _SA, tenant=None),
    _p("principal_identities", _SA, tenant=None),
    _p("operator_grants", _SA, tenant=None),
    _p("operator_sessions", _SA, tenant=None),
    _p("account_sessions", _SA, tenant=None),  # migration 0107
    _p("platform_operations", _SA, tenant=None),  # migration 0108
)
PROPOSED_AUTH_0085: dict[str, RelationPolicy] = {e.table: e for e in _AUTH_0085}
# Lookup table for classification: current live tables plus the proposed auth authority set.
KNOWN: dict[str, RelationPolicy] = {**CATALOG, **PROPOSED_AUTH_0085}
if len(KNOWN) != len(CATALOG) + len(PROPOSED_AUTH_0085):  # pragma: no cover - self check
    raise RuntimeError("proposed relation duplicates a current one")

# Deferred (dedicated-database-cell placement, ADR-deferred): never live, never classified.
PROTOTYPE_RELATIONS: frozenset[str] = frozenset(
    """placement_cells tenant_database_allocations tenant_placements placement_events""".split()
)
if PROTOTYPE_RELATIONS & KNOWN.keys():  # pragma: no cover - import-time self check
    raise RuntimeError("prototype relation classified as live")


def policy_for(schema: str, table: str) -> RelationPolicy:
    """Return the policy or refuse. Prototype names are refused explicitly, not guessed."""
    if schema != SCHEMA or table in PROTOTYPE_RELATIONS or table not in KNOWN:
        raise UnclassifiedRelationError("relation is not an approved live classified table")
    return KNOWN[table]


def barrier_targets() -> list[tuple[str, str, str]]:
    """(schema, table, scope_column) for tables the fixed RLS barrier can protect.

    Pure data for a reviewed maintenance run via `install_fixed_tenant_policy`; applying it to
    live tables is a separate gated rollout. Tables without a UUID tenant locator are absent.
    """
    return [(p.schema, p.table, p.tenant_locator) for p in _ENTRIES if p.tenant_locator]


def expected_live(live_tables: set[str]) -> set[str]:
    """Current tables, plus the proposed auth set only when the tree actually discovers it."""
    discovered = bool(live_tables & PROPOSED_AUTH_0085.keys())
    return set(CATALOG) | (set(PROPOSED_AUTH_0085) if discovered else set())


def coverage_gaps(live_tables: set[str]) -> tuple[set[str], set[str]]:
    """(unclassified live tables, expected names that are not live). Both must be empty.

    The proposed auth set is all-or-none: a partial presence reports the missing names.
    """
    expected = expected_live(live_tables)
    return live_tables - expected, expected - live_tables
