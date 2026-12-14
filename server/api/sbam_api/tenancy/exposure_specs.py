# ruff: noqa: E501
"""Reviewed, table-specific runtime exposure for fixed tenant LOGINs (M4).

Each live relation gets exactly one `TableExposure`: which privileges each purpose
receives, whether the tenant barrier (ENABLE+FORCE restrictive RLS on the tenant locator) applies,
and why. Nothing is derived by wildcard: `exposure_for` refuses an unclassified table and the tests
require every catalogued table to have a spec. No privilege is ever granted on
TRUNCATE/REFERENCES/TRIGGER, and no table gets DELETE unless it is on the reviewed hard-delete list.

Reviewed policy:
* Tenant domain / derivative / audit tables: READ = SELECT; COMMAND and JOB = SELECT/INSERT/UPDATE.
* Immutable/append-only stores: INSERT (+SELECT) only: never UPDATE/DELETE.
* Tenant-scoped authority tables (users, memberships, invitations, approvals, provisioning, session
  authority): SELECT for READ; SELECT/INSERT/UPDATE for COMMAND so the joined authorization command
  can write them inside the guarded transaction. The tenant barrier stops cross-tenant access; the
  actor/session guard remains the joined command's job.
* Platform authority tables WITHOUT a tenant locator (global principals/sessions/issuers, financial
  ledgers, rate windows, revoked sessions): no exposure to any tenant principal (separate authority
  or finance identities, or reviewed routines).
* Private actor stores (threads, notifications, connections): PRIVATE purpose only. PRIVATE also
  receives SELECT where READ does (and INSERT on audit_log): mixed handlers read domain context.
* Platform catalogs (filetype/runtime registries): READ = SELECT for every purpose; written by a
  reviewed publisher, never by tenant principals.
"""

from dataclasses import dataclass

from sbam_api.tenancy.policy_catalog import CATALOG, Classification, RelationPolicy, policy_for
from sbam_api.tenancy.principal_sessions import PrincipalPurpose

READ, JOB, COMMAND, PRIVATE = (
    PrincipalPurpose.READ,
    PrincipalPurpose.JOB,
    PrincipalPurpose.COMMAND,
    PrincipalPurpose.PRIVATE,
)
SEL = ("SELECT",)
SIU = ("INSERT", "SELECT", "UPDATE")
SIUD = ("DELETE", "INSERT", "SELECT", "UPDATE")
INS = ("INSERT", "SELECT")

# Tables whose rows are never changed after insert (history, evidence, versions).
APPEND_ONLY = frozenset(
    "audit_log master_entry_versions master_snapshots llm_calls sow_exports "
    "sow_impacts "
    "sub_skill_edits test_runs gate_results".split()
)
# Evidence tables any principal of the tenant may append to (never update/delete).
AUDIT_APPEND = frozenset({"audit_log", "notification_outbox"})
# Reviewed hard-delete tables (everything else is soft-deleted through deleted_at).
HARD_DELETE = frozenset(
    "upload_reservations llm_derivatives llm_inflight llm_budget_reservations embedding_cache "
    "project_members tenant_srim_defaults test_cases".split()
)
# Tenant-scoped authority tables exposed to the COMMAND principal (joined command).
TENANT_AUTHORITY = frozenset(
    "users project_members invitations email_outbox account_approvals "
    "identity_provisioning_operations "
    "tenant_principal_bindings customer_security_epochs customer_session_admissions "
    "customer_session_challenges customer_session_leases customer_session_operations".split()
)
# Read-only for tenant principals: the tenant's own row; changes are platform operations. The email-domain
# policy tables are read by the tenant (GET, impact) and written ONLY by `bam_auth.email_policy_update_v1`.
READ_ONLY = frozenset({"tenants", "tenant_email_policy", "tenant_email_domain"})


# Column-limited extras for background jobs that must touch an authority table narrowly. Table
# privilege stays empty for the purpose; only these exact columns are granted.
JOB_COLUMNS: dict[str, tuple[str, tuple[str, ...]]] = {
    # The identity-provider sync relay reads user rows and clears/sets ONLY its own sync mark.
    "users": ("UPDATE", ("idp_sync_pending_at", "idp_synced_roles", "updated_at")),
}
# Column-limited extras that need more than one privilege (table-level SELECT is implied for every table here).
# The provisioning executor (ADR 0050) owns its journal: it creates and advances `identity_provisioning_operations`
# rows. It reads accepted `invitations` to discover work and gets NO write on them. It never writes `users`: the
# mirror changes only through `bam_auth.apply_provisioning_mirror_v1` (db/auth_provisioning_sql.py).
JOB_EXTRA_COLUMNS: dict[str, tuple[tuple[str, tuple[str, ...]], ...]] = {
    "identity_provisioning_operations": (
        (
            "INSERT",
            (
                "id",
                "tenant_id",
                "created_at",
                "updated_at",
                "deleted_at",
                "created_by",
                "row_version",
                "source_kind",
                "source_id",
                "request_snapshot",
                "ownership_marker",
                "state",
                "checkpoint",
                "attempts",
                "lease_fence",
                # NULL at insert; the ORM names every mapped column, and the CHECK constraints (lease pair,
                # checkpoint/subject) keep an inserted row consistent.
                "idp_subject",
                "lease_owner",
                "lease_until",
                "next_attempt_at",
                "last_error_code",
            ),
        ),
        (
            "UPDATE",
            (
                "idp_subject",
                "state",
                "checkpoint",
                "attempts",
                "lease_fence",
                "lease_owner",
                "lease_until",
                "next_attempt_at",
                "last_error_code",
                "updated_at",
                "row_version",
            ),
        ),
    ),
    "invitations": (),
}


# The PRIVATE notification relay (C4a, docs/security/phase-c4-private-notification-authority-contract.md) marks an
# intent dispatched and nothing else: PRIVATE may update ONLY these delivery-state columns of `notification_outbox`,
# never `type`, `payload`, `audit_id`, `tenant_id` or `created_at`, so it can mark delivery but never rewrite an
# intent. (PRIVATE already reads that table and writes `notifications`, a PRIVATE-actor store.)
PRIVATE_EXTRA_COLUMNS: dict[str, tuple[tuple[str, tuple[str, ...]], ...]] = {
    "notification_outbox": (("UPDATE", ("dispatched_at", "attempts", "last_error")),),
}


@dataclass(frozen=True, slots=True)
class TableExposure:
    table: str
    privileges: dict[PrincipalPurpose, tuple[str, ...]]
    barrier: bool
    reason: str

    def for_purpose(self, purpose: PrincipalPurpose) -> tuple[str, ...]:
        return self.privileges.get(purpose, ())


def _spec(policy: RelationPolicy) -> TableExposure:
    table, cls = policy.table, policy.classification
    barrier = policy.tenant_locator is not None
    if cls is Classification.SECURITY_AUTHORITY and table not in TENANT_AUTHORITY | READ_ONLY:
        return TableExposure(table, {}, barrier, "platform/global authority: no tenant exposure")
    if table in READ_ONLY:
        return TableExposure(
            table,
            {READ: SEL, COMMAND: SEL, JOB: SEL, PRIVATE: SEL},
            barrier,
            "own tenant row only (barrier on id); changes are platform operations",
        )
    if cls is Classification.PRIVATE_ACTOR and table not in TENANT_AUTHORITY:
        return TableExposure(
            table,
            {PRIVATE: SIUD if table in HARD_DELETE else SIU},
            barrier,
            "private actor content: PRIVATE purpose only; actor contract in the application",
        )
    if cls is Classification.PLATFORM_CATALOG:
        return TableExposure(
            table,
            {p: SEL for p in (READ, JOB, COMMAND)},
            barrier,
            "published platform catalog: read-only for every tenant principal",
        )
    write: tuple[str, ...] = INS if table in APPEND_ONLY or cls is Classification.AUDIT else SIU
    if table in HARD_DELETE:
        write = SIUD
    reads = SEL
    privileges: dict[PrincipalPurpose, tuple[str, ...]] = {READ: reads, COMMAND: write, JOB: write}
    if cls is Classification.AUDIT:
        privileges = {READ: SEL, COMMAND: INS, JOB: INS}
    if table in TENANT_AUTHORITY:
        privileges = {READ: SEL, COMMAND: write}  # jobs never write authority tables
    if table == "audit_log":
        privileges[JOB] = ("INSERT", "SELECT")  # jobs append evidence and check their own run row
    if table in JOB_COLUMNS or table in JOB_EXTRA_COLUMNS:
        privileges[JOB] = SEL  # plus the exact column grants made by `grant_exposure`
    if table in AUDIT_APPEND:
        # Reads that are themselves audited (exports, denials) append evidence rows; append-only,
        # confined to the caller's own tenant by the barrier's WITH CHECK.
        privileges[READ] = INS
    # A handler over private stores also reads domain rows (project context, expected names): the
    # PRIVATE principal may SELECT what READ may (same tenant barrier) and append audit evidence;
    # it never writes domain tables, and no non-private principal ever reaches private stores.
    privileges[PRIVATE] = INS if cls is Classification.AUDIT else SEL
    return TableExposure(table, privileges, barrier, f"{cls.value} reviewed exposure")


def all_exposures() -> dict[str, TableExposure]:
    return {name: _spec(policy) for name, policy in CATALOG.items()}


def exposure_for(table: str) -> TableExposure:
    return _spec(policy_for("sbam", table))
