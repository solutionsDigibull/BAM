"""Maintenance-only privilege plan: validate, apply atomically, audit. Never run at startup.

Scope is an exact reviewed plan, never a blanket change: named revoke roles, named owner roles,
named relations from `policy_catalog`, and exact reviewed view/routine exposures. Current
`sbam_app` and every PUBLIC/default-ACL path outside the plan are left untouched; PUBLIC is
revoked only when the plan sets `revoke_public` for its listed relations. Revoking raw tenant
rights never creates an actor, GUC or tenant-switching authority: a private/command exposure
needs a named trusted actor contract and the sender-bound purpose of the registered LOGIN.

`apply_privilege_plan` runs inside a caller-owned maintenance transaction under a savepoint:
any refusal or post-check violation rolls back every statement it issued. It is authorized only
for a synthetic fixture until an exact owner review/cutover.
"""

import inspect
import re
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from psycopg import sql
from sbam_api.tenancy.policy_catalog import (
    KNOWN,
    SCHEMA,
    Classification,
    Gate,
    RelationPolicy,
    policy_for,
)
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_api.tenancy.tenant_policy_repository import (
    TenantPolicyTarget,
    install_fixed_tenant_policy,
)
from sqlalchemy import Connection

_IDENT = re.compile(r"[a-z][a-z0-9_]{0,62}")
_RECEIPT = re.compile(r"[0-9a-f]{64}")
_PROBE_SCHEMA = "bam_policy_probe"
_CONTRACT = re.compile(r"[a-z][a-z0-9_.:-]{2,95}")
_SIGNATURE = re.compile(
    r"(?P<schema>[a-z][a-z0-9_]{0,62})\.(?P<name>[a-z][a-z0-9_]{0,62})"
    r"\((?P<args>[a-z0-9_ ,\[\]]*)\)"
)
# Never an allowlisted target by name: current broad app role and cluster/system roles.
_FORBIDDEN_ROLES = frozenset({"sbam_app", "sbam", "postgres", "public", "bam_guard_owner"})
_TABLE_PRIVILEGES = "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
_ROLE_FLAGS = "rolsuper OR r.rolbypassrls OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication"
_ROUTINE_SEARCH_PATH = "search_path=pg_catalog,pg_temp"
_GUC_AUTHORITY = re.compile(
    r"current_setting\s*\(|set_config\s*\(|set\s+(local\s+|session\s+)?role\b|"
    r"session_authorization|current_user",
    re.IGNORECASE,
)


class PrivilegePlanError(ValueError):
    """Refusal; the message never carries SQL text, role passwords or row data."""


class RoutineAccess(StrEnum):
    """Only these reviewed kinds exist; there is deliberately no human/admin kind."""

    TENANT_READ = "tenant_read"
    TENANT_JOB = "tenant_job"
    TENANT_COMMAND = "tenant_command"
    PRIVATE_ACTOR = "private_actor"


P = PrincipalPurpose
_ACCESS_PURPOSES: dict[RoutineAccess, frozenset[PrincipalPurpose]] = {
    RoutineAccess.TENANT_READ: frozenset({P.READ, P.COMMAND}),
    RoutineAccess.TENANT_JOB: frozenset({P.JOB}),
    RoutineAccess.TENANT_COMMAND: frozenset({P.COMMAND}),
    RoutineAccess.PRIVATE_ACTOR: frozenset({P.PRIVATE}),
}


@dataclass(frozen=True, slots=True)
class ViewGrant:
    name: str
    columns: tuple[str, ...]
    bases: tuple[str, ...]  # catalogue tables the view reads; must equal actual dependencies
    roles: tuple[str, ...]
    actor_contract: str | None = None
    schema: str = SCHEMA
    # SHA-256 receipt of the owner-approved immutable definition (see `view_receipt`).
    receipt_sha256: str = ""
    redaction_contract: str | None = None
    # Project/actor-scoped bases may only be a non-sensitive tenant-public aggregate; a named
    # contract is reviewed provenance, never human authority for a generic LOGIN.
    aggregate_contract: str | None = None


@dataclass(frozen=True, slots=True)
class RoutineGrant:
    signature: str  # exact `schema.name(argtypes)`; one overload only
    bases: tuple[str, ...]
    roles: tuple[str, ...]
    access: RoutineAccess
    actor_contract: str | None = None
    # SHA-256 receipt of the owner-approved immutable definition (see `routine_receipt`).
    receipt_sha256: str = ""
    redaction_contract: str | None = None


@dataclass(frozen=True, slots=True)
class PrivilegePlan:
    owners: tuple[str, ...]  # exact NOLOGIN object owners; may own, never receive
    revoke_roles: tuple[str, ...]  # exact generic roles to strip of raw rights
    relations: tuple[str, ...]  # catalogue tables swept; unknown => refusal
    revoke_public: bool = False
    default_acl_owners: tuple[str, ...] = ()
    views: tuple[ViewGrant, ...] = ()
    routines: tuple[RoutineGrant, ...] = ()
    require_full_coverage: bool = True
    # Explicit attestation that old writers/maintenance DDL are drained and serialized.
    writers_drained: bool = False


def _ident(value: str, what: str) -> str:
    if not isinstance(value, str) or _IDENT.fullmatch(value) is None:
        raise PrivilegePlanError(f"restricted {what} identifier required")
    return value


def _contract(value: str | None) -> str:
    if value is None or _CONTRACT.fullmatch(value) is None:
        raise PrivilegePlanError("named trusted actor contract required; missing contract denies")
    try:
        uuid.UUID(value)
    except ValueError:
        return value
    raise PrivilegePlanError("an invented UUID is not an actor contract")


def _receipt(value: str) -> str:
    if not isinstance(value, str) or _RECEIPT.fullmatch(value) is None:
        raise PrivilegePlanError("owner-approved immutable definition receipt required")
    return value


def _scoped(bases: list[RelationPolicy]) -> bool:
    return any(b.project_locator or b.actor_locator for b in bases)


def _needs_redaction(bases: list[RelationPolicy]) -> bool:
    return any(Gate.REDACTION_CONTRACT in b.gates for b in bases)


def _bases(names: tuple[str, ...]) -> list[RelationPolicy]:
    if not names:
        raise PrivilegePlanError("exposure must declare its catalogue base relations")
    return [policy_for(SCHEMA, name) for name in names]


def _exposure_purposes(
    bases: list[RelationPolicy], access: frozenset[PrincipalPurpose] | None
) -> frozenset[PrincipalPurpose]:
    allowed = frozenset(PrincipalPurpose)
    for base in bases:
        allowed &= base.allowed_purposes
    if access is not None:
        allowed &= access
    if not allowed:
        raise PrivilegePlanError("no principal purpose may receive this exposure")
    return allowed


def _needs_actor(bases: list[RelationPolicy], access: RoutineAccess | None) -> bool:
    return (
        access in (RoutineAccess.PRIVATE_ACTOR, RoutineAccess.TENANT_COMMAND)
        or any(Gate.ACTOR_CONTRACT in b.gates for b in bases)
        or any(b.classification is Classification.PRIVATE_ACTOR for b in bases)
    )


def validate_plan(plan: PrivilegePlan) -> dict[str, frozenset[PrincipalPurpose]]:
    """Pure static refusal. Returns the allowed purposes per exposure key (view/signature)."""
    if not isinstance(plan, PrivilegePlan):
        raise PrivilegePlanError("explicit privilege plan required")
    owners = {_ident(o, "owner") for o in plan.owners}
    revokes = {_ident(r, "role") for r in plan.revoke_roles}
    if plan.writers_drained is not True:
        raise PrivilegePlanError("explicit writer-drain/DDL-serialization attestation required")
    if not owners or not plan.relations:
        raise PrivilegePlanError("exact owner and relation allowlists required")
    granted: set[str] = set()
    for view in plan.views:
        granted.update(_ident(r, "role") for r in view.roles)
    for routine in plan.routines:
        granted.update(_ident(r, "role") for r in routine.roles)
    named = owners | revokes | granted
    if named & _FORBIDDEN_ROLES:
        raise PrivilegePlanError("role is reserved and cannot be a plan target")
    if owners & (revokes | granted):
        raise PrivilegePlanError("an owner can neither be revoked nor receive grants")
    if set(plan.default_acl_owners) - owners:
        raise PrivilegePlanError("default ACL owner must be an allowlisted owner")
    if plan.revoke_public and set(plan.default_acl_owners) != owners:
        raise PrivilegePlanError("revoking PUBLIC requires global default handling per owner")
    for name in plan.relations:
        TenantPolicyTarget(SCHEMA, name)  # identifier/protected-schema validation, reused
        policy_for(SCHEMA, name)
    if len(set(plan.relations)) != len(plan.relations):
        raise PrivilegePlanError("duplicate relation")
    out: dict[str, frozenset[PrincipalPurpose]] = {}
    for view in plan.views:
        if view.schema != SCHEMA or _IDENT.fullmatch(view.name) is None:
            raise PrivilegePlanError("restricted view identifier required")
        if not view.columns or any(_IDENT.fullmatch(c) is None for c in view.columns):
            raise PrivilegePlanError("explicit column list required; no blanket view SELECT")
        if len(set(view.columns)) != len(view.columns) or not view.roles:
            raise PrivilegePlanError("duplicate column or empty role list")
        bases = _bases(view.bases)
        _receipt(view.receipt_sha256)
        if _needs_actor(bases, None):
            _contract(view.actor_contract)
        if _needs_redaction(bases):
            _contract(view.redaction_contract)
        private = any(b.classification is Classification.PRIVATE_ACTOR for b in bases)
        if _scoped(bases) and not private:
            # Project selection is human/actor-dependent: only a reviewed non-sensitive
            # aggregate may be a generic READ view; everything else needs a COMMAND routine.
            _contract(view.aggregate_contract)
        out["view:" + view.name] = _exposure_purposes(
            bases, frozenset({PrincipalPurpose.READ}) if _scoped(bases) and not private else None
        )
    for routine in plan.routines:
        match = _SIGNATURE.fullmatch(routine.signature)
        if match is None or match["schema"] != SCHEMA or not routine.roles:
            raise PrivilegePlanError("exact reviewed sbam routine signature required")
        if not isinstance(routine.access, RoutineAccess):
            raise PrivilegePlanError("reviewed routine access kind required")
        bases = _bases(routine.bases)
        _receipt(routine.receipt_sha256)
        if _needs_actor(bases, routine.access):
            _contract(routine.actor_contract)
        if _needs_redaction(bases):
            _contract(routine.redaction_contract)
        if _scoped(bases) and routine.access not in (
            RoutineAccess.TENANT_COMMAND,
            RoutineAccess.PRIVATE_ACTOR,
        ):
            raise PrivilegePlanError("project/actor-scoped data needs an actor-verified routine")
        out["routine:" + routine.signature] = _exposure_purposes(
            bases, _ACCESS_PURPOSES[routine.access]
        )
    return out


def revoke_statements(
    roles: tuple[str, ...], table: str, columns: tuple[str, ...], *, public: bool
) -> list[str]:
    """Quoted REVOKEs for one catalogue table: table-level, then every column-level path."""
    targets: list[sql.Composable] = [sql.Identifier(r) for r in roles]
    if public:
        targets.append(sql.SQL("PUBLIC"))
    if not targets:
        return []
    who = sql.SQL(",").join(targets)
    rel = sql.Identifier(SCHEMA, table)
    cols = sql.SQL(",").join(sql.Identifier(c) for c in columns)
    return [
        sql.SQL("REVOKE {} ON TABLE {} FROM {}")
        .format(sql.SQL(_TABLE_PRIVILEGES), rel, who)
        .as_string(),
        sql.SQL("REVOKE ALL ({}) ON TABLE {} FROM {}").format(cols, rel, who).as_string(),
    ]


# The only bam_guard routines a runtime login may execute besides its reviewed grants: the barrier's
# binding lookup, and the read-only membership predicate the pool manager calls as the login after
# connecting (`principal_sessions`). Both are SECURITY DEFINER with a fixed search_path.
REVIEWED_GUARD_HELPERS = frozenset(
    {"bam_guard.tenant_binding()", "bam_guard.runtime_membership_ok(oid,text)"}
)

# A runtime login may be a member of the shared per-purpose runtime group
# (`tenancy/runtime_groups`): an inert NOLOGIN role with no attributes. Any OTHER membership is
# still refused. The groups are
# the grant vehicle for the logins' reviewed exposure, so every raw-path sweep below includes them,
# and the audit evaluates EFFECTIVE privileges (inheritance included): nothing can hide in a group.
_REVIEWED_GROUP = (
    "(left(g.rolname,7)='bam_rt_' AND NOT g.rolcanlogin AND NOT g.rolsuper "
    "AND NOT g.rolbypassrls AND NOT g.rolcreaterole AND NOT g.rolcreatedb "
    "AND NOT g.rolreplication)"
)


def _reviewed_groups(conn: Connection, logins: tuple[str, ...]) -> tuple[str, ...]:
    """The reviewed runtime groups these logins belong to (empty when none)."""
    if not logins:
        return ()
    query = (  # constants only: _REVIEWED_GROUP is a module literal, the names are bound parameters
        "SELECT DISTINCT g.rolname FROM pg_catalog.pg_auth_members m "  # noqa: S608
        "JOIN pg_catalog.pg_roles u ON u.oid=m.member "
        "JOIN pg_catalog.pg_roles g ON g.oid=m.roleid "
        "WHERE u.rolname=ANY(%s) AND " + _REVIEWED_GROUP + " ORDER BY 1"
    )
    rows = conn.exec_driver_sql(
        query,
        (list(logins),),
    ).scalars()
    return tuple(rows)


def _roles_ok(conn: Connection, names: set[str], *, login: bool | None) -> dict[str, int]:
    found: dict[str, int] = {}
    for name in sorted(names):
        row = conn.exec_driver_sql(
            "SELECT r.oid,r.rolcanlogin,(r.rolsuper OR r.rolbypassrls OR r.rolcreaterole "  # noqa: S608
            "OR r.rolcreatedb OR r.rolreplication),"
            "EXISTS(SELECT 1 FROM pg_catalog.pg_auth_members m "
            "JOIN pg_catalog.pg_roles g ON g.oid=m.roleid WHERE m.member=r.oid AND NOT "
            + _REVIEWED_GROUP
            + "),"
            "EXISTS(SELECT 1 FROM pg_catalog.pg_database d WHERE d.datdba=r.oid) OR "
            "EXISTS(SELECT 1 FROM pg_catalog.pg_class c WHERE c.relowner=r.oid) OR "
            "EXISTS(SELECT 1 FROM pg_catalog.pg_proc p WHERE p.proowner=r.oid) OR "
            "EXISTS(SELECT 1 FROM pg_catalog.pg_namespace n WHERE n.nspowner=r.oid) "
            "FROM pg_catalog.pg_roles r WHERE r.rolname=%s",
            (name,),
        ).one_or_none()
        if row is None:
            raise PrivilegePlanError("plan role does not exist")
        oid, can_login, flagged, member, owns = row
        if flagged or (login is not None and can_login != login):
            raise PrivilegePlanError("plan role has unsafe attributes or wrong login mode")
        if login is False:
            granted_to = conn.exec_driver_sql(
                "SELECT 1 FROM pg_catalog.pg_auth_members WHERE roleid=%s", (oid,)
            ).first()
            if granted_to is not None or member:
                raise PrivilegePlanError("owner must have no membership paths")
        elif member or owns:
            raise PrivilegePlanError("runtime role must not inherit, own or be a member")
        found[name] = oid
    return found


def _binding_purposes(conn: Connection, role: str) -> PrincipalPurpose:
    row = conn.exec_driver_sql(
        "SELECT b.purpose FROM bam_guard.principal_bindings b "
        "JOIN pg_catalog.pg_roles r ON r.oid=b.role_oid "
        "WHERE r.rolname=%s AND b.role_name=r.rolname AND b.state='ACTIVE' "
        "AND clock_timestamp()<b.valid_until",
        (role,),
    ).one_or_none()
    if row is None:
        raise PrivilegePlanError("granted role has no active protected principal binding")
    return PrincipalPurpose(row[0])


def _live_relations(conn: Connection, owners: set[str]) -> dict[str, tuple[int, str, bool]]:
    rows = conn.exec_driver_sql(
        "SELECT c.relname,c.oid,r.rolname,c.relkind,c.relispartition,"
        "c.relrowsecurity AND c.relforcerowsecurity "
        "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
        "JOIN pg_catalog.pg_roles r ON r.oid=c.relowner "
        "WHERE n.nspname=%s AND c.relkind IN ('r','p','f','m','v')",
        (SCHEMA,),
    ).all()
    out: dict[str, tuple[int, str, bool]] = {}
    for name, oid, owner, kind, partition, forced in rows:
        if owner not in owners:
            raise PrivilegePlanError("schema object has a non-allowlisted owner")
        if kind in ("p", "f", "m") or partition:
            raise PrivilegePlanError("partition/foreign/materialized relations need review")
        out[name] = (oid, kind, bool(forced))
    return out


_VIEW_DIGEST = (
    "SELECT pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to("
    "pg_catalog.pg_get_viewdef(c.oid,true)||'|'||"
    "coalesce(pg_catalog.array_to_string(c.reloptions,','),'')||'|'||r.rolname,'UTF8')),'hex') "
    "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_roles r ON r.oid=c.relowner "
    "WHERE c.oid=pg_catalog.to_regclass(%s) AND c.relkind='v'"
)
_ROUTINE_DIGEST = (
    "SELECT pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to("
    "pg_catalog.pg_get_functiondef(p.oid)||'|'||r.rolname,'UTF8')),'hex') "
    "FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_roles r ON r.oid=p.proowner "
    "WHERE p.oid=pg_catalog.to_regprocedure(%s)"
)


def view_receipt(conn: Connection, schema_view: str) -> str:
    """Digest an exact view definition for the owner review that approves it."""
    conn.exec_driver_sql("SET LOCAL search_path=pg_catalog,pg_temp")
    return str(conn.exec_driver_sql(_VIEW_DIGEST, (schema_view,)).scalar_one())


def routine_receipt(conn: Connection, signature: str) -> str:
    """Digest an exact routine definition+owner for the owner review that approves it."""
    conn.exec_driver_sql("SET LOCAL search_path=pg_catalog,pg_temp")
    return str(conn.exec_driver_sql(_ROUTINE_DIGEST, (signature,)).scalar_one())


def _check_view(conn: Connection, view: ViewGrant, live: dict[str, tuple[int, str, bool]]) -> None:
    entry = live.get(view.name)
    if entry is None or entry[1] != "v":
        raise PrivilegePlanError("reviewed view does not exist")
    options = conn.exec_driver_sql(
        "SELECT coalesce(reloptions,'{}') FROM pg_catalog.pg_class WHERE oid=%s", (entry[0],)
    ).scalar_one()
    flat = {str(o).replace(" ", "").lower() for o in options}
    if "security_barrier=true" not in flat and "security_barrier=on" not in flat:
        raise PrivilegePlanError("view must be security_barrier")
    if flat & {"security_invoker=true", "security_invoker=on"}:
        raise PrivilegePlanError("invoker view would need raw table rights")
    actual_cols = {
        r[0]
        for r in conn.exec_driver_sql(
            "SELECT attname FROM pg_catalog.pg_attribute WHERE attrelid=%s "
            "AND attnum>0 AND NOT attisdropped",
            (entry[0],),
        )
    }
    if not set(view.columns) <= actual_cols:
        raise PrivilegePlanError("reviewed view column missing")
    rel_deps = conn.exec_driver_sql(
        "SELECT DISTINCT n.nspname,c.relname,c.relkind FROM pg_catalog.pg_rewrite rw "
        "JOIN pg_catalog.pg_depend d ON d.objid=rw.oid "
        "AND d.classid='pg_catalog.pg_rewrite'::regclass "
        "AND d.refclassid='pg_catalog.pg_class'::regclass "
        "JOIN pg_catalog.pg_class c ON c.oid=d.refobjid "
        "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
        "WHERE rw.ev_class=%s AND d.refobjid<>%s",
        (entry[0], entry[0]),
    ).all()
    if any(n != SCHEMA or k != "r" for n, _r, k in rel_deps):
        raise PrivilegePlanError("view reads a foreign-schema or non-table relation")
    if {r for _n, r, _k in rel_deps} != set(view.bases):
        raise PrivilegePlanError("view dependencies differ from reviewed base relations")
    foreign_functions = conn.exec_driver_sql(
        "SELECT DISTINCT n.nspname||'.'||p.proname FROM pg_catalog.pg_rewrite rw "
        "JOIN pg_catalog.pg_depend d ON d.objid=rw.oid "
        "AND d.classid='pg_catalog.pg_rewrite'::regclass "
        "AND d.refclassid='pg_catalog.pg_proc'::regclass "
        "JOIN pg_catalog.pg_proc p ON p.oid=d.refobjid "
        "JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace "
        "WHERE rw.ev_class=%s AND n.nspname<>'pg_catalog'",
        (entry[0],),
    ).all()
    if foreign_functions:
        raise PrivilegePlanError("view calls a non-built-in routine; review it separately")
    if view_receipt(conn, f"{SCHEMA}.{view.name}") != view.receipt_sha256:
        raise PrivilegePlanError("view definition differs from the owner-approved receipt")


def _require_barrier(live: dict[str, tuple[int, str, bool]], bases: list[RelationPolicy]) -> None:
    for base in bases:
        if Gate.TENANT_BARRIER in base.gates and not live.get(base.table, (0, "", False))[2]:
            raise PrivilegePlanError("base relation lacks ENABLE+FORCE RLS barrier")


_POLICY_ROWS = (
    "SELECT polname,polcmd,polpermissive,"
    "(SELECT coalesce(pg_catalog.array_agg(x ORDER BY x),'{}') FROM unnest(polroles) x),"
    "pg_catalog.pg_get_expr(polqual,polrelid),pg_catalog.pg_get_expr(polwithcheck,polrelid) "
    "FROM pg_catalog.pg_policy WHERE polrelid=%s "
    "AND polname IN ('bam_fixed_scope','bam_fixed_identity') ORDER BY polname"
)


_Row = tuple[Any, ...]
_Expected = tuple[_Row, _Row | None]  # (restrictive scope row, fresh-table positive entry row)


def _probe_rows(conn: Connection, locator: str, *, positive: bool) -> list[_Row]:
    """Run the reused installer on a throwaway table inside a rolled-back savepoint."""
    if conn.exec_driver_sql(
        "SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname=%s", (_PROBE_SCHEMA,)
    ).first():
        raise PrivilegePlanError("policy probe schema already exists")
    probe = conn.begin_nested()
    try:
        conn.exec_driver_sql(
            sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(_PROBE_SCHEMA)).as_string()
        )
        conn.exec_driver_sql(
            sql.SQL("CREATE TABLE {} ({} uuid)")
            .format(sql.Identifier(_PROBE_SCHEMA, "probe"), sql.Identifier(locator))
            .as_string()
        )
        options: dict[str, bool] = {"positive_entry": True} if positive else {}
        install_fixed_tenant_policy(
            conn, TenantPolicyTarget(_PROBE_SCHEMA, "probe", locator), **options
        )
        oid = conn.exec_driver_sql(
            "SELECT %s::pg_catalog.regclass::oid", (f"{_PROBE_SCHEMA}.probe",)
        ).scalar_one()
        return [tuple(r) for r in conn.exec_driver_sql(_POLICY_ROWS, (oid,)).all()]
    finally:
        probe.rollback()


def _expected_policies(conn: Connection, locator: str, cache: dict[str, _Expected]) -> None:
    """Derive the exact approved policy text from the real installer, never from a string.

    Default install is the restrictive scope barrier only. A positive `bam_fixed_identity`
    entry is the installer's explicit fresh-table option; an older installer without that
    option emitted both policies by default, so its identity row is read from that default run.
    """
    if locator in cache:
        return
    default = {r[0]: r for r in _probe_rows(conn, locator, positive=False)}
    if "positive_entry" in inspect.signature(install_fixed_tenant_policy).parameters:
        identity = {r[0]: r for r in _probe_rows(conn, locator, positive=True)}.get(
            "bam_fixed_identity"
        )
    else:
        identity = default.get("bam_fixed_identity")
    if "bam_fixed_scope" not in default:
        raise PrivilegePlanError("installer produced no restrictive scope policy")
    cache[locator] = (default["bam_fixed_scope"], identity)


def _check_barrier_policies(
    conn: Connection, oid: int, locator: str, cache: dict[str, _Expected]
) -> None:
    """Exact command/roles/USING/WITH CHECK comparison; names alone prove nothing.

    The restrictive scope policy must match exactly. A `bam_fixed_identity` entry is accepted
    only if byte-identical to the installer's positive entry AND no other permissive policy
    exists (fresh/reviewed table): it must never sit beside owner/project permissives.
    """
    _expected_policies(conn, locator, cache)
    scope, identity = cache[locator]
    actual = {r[0]: tuple(r) for r in conn.exec_driver_sql(_POLICY_ROWS, (oid,)).all()}
    if actual.get("bam_fixed_scope") != scope:
        raise PrivilegePlanError("fixed tenant barrier policies differ from the approved text")
    if "bam_fixed_identity" in actual:
        if identity is None or actual["bam_fixed_identity"] != identity:
            raise PrivilegePlanError("fixed tenant barrier identity entry differs from approved")
        others = conn.exec_driver_sql(
            "SELECT count(*) FROM pg_catalog.pg_policy WHERE polrelid=%s AND polpermissive "
            "AND polname<>'bam_fixed_identity'",
            (oid,),
        ).scalar_one()
        if others:
            raise PrivilegePlanError(
                "positive barrier entry only allowed without other permissives"
            )


def _check_bases(
    conn: Connection,
    live: dict[str, tuple[int, str, bool]],
    names: tuple[str, ...],
    cache: dict[str, _Expected],
) -> None:
    bases = [policy_for(SCHEMA, b) for b in names]
    _require_barrier(live, bases)
    for base in bases:
        if Gate.TENANT_BARRIER in base.gates and base.tenant_locator is not None:
            _check_barrier_policies(conn, live[base.table][0], base.tenant_locator, cache)


def _check_routine(conn: Connection, grant: RoutineGrant, owners: set[str]) -> str:
    match = _SIGNATURE.fullmatch(grant.signature)
    assert match is not None  # noqa: S101 - statically validated
    row = conn.exec_driver_sql(
        "SELECT p.oid,p.pronamespace,p.proname,r.rolname,p.prosecdef,p.prokind,p.proconfig,"
        "p.prosrc,p.oid::pg_catalog.regprocedure::text,"
        "(SELECT count(*) FROM pg_catalog.pg_proc o WHERE o.pronamespace=p.pronamespace "
        "AND o.proname=p.proname) "
        "FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_roles r ON r.oid=p.proowner "
        "WHERE p.oid=pg_catalog.to_regprocedure(%s)",
        (grant.signature,),
    ).one_or_none()
    if row is None:
        raise PrivilegePlanError("reviewed routine signature does not exist")
    _oid, _ns, _name, owner, definer, kind, config, source, canonical, overloads = row
    if overloads != 1:
        raise PrivilegePlanError("unknown routine overload present")
    if owner not in owners or kind != "f" or not definer:
        raise PrivilegePlanError("routine must be a plain SECURITY DEFINER of an allowed owner")
    cfg = [str(c).replace(" ", "") for c in (config or [])]
    if cfg != [_ROUTINE_SEARCH_PATH]:
        raise PrivilegePlanError("routine search_path must be pinned to pg_catalog,pg_temp only")
    if _GUC_AUTHORITY.search(source or ""):
        raise PrivilegePlanError("routine derives authority from GUC/role switching")
    # Not a proof of safety: the approved immutable definition must match byte for byte.
    if routine_receipt(conn, grant.signature) != grant.receipt_sha256:
        raise PrivilegePlanError("routine definition differs from the owner-approved receipt")
    return str(canonical)


def _violations(conn: Connection, plan: PrivilegePlan, grants: dict[str, set[str]]) -> list[str]:
    """Effective-privilege audit (includes PUBLIC and inheritance via has_*_privilege)."""
    bad: list[str] = []
    revokes = list(plan.revoke_roles)
    everyone = revokes + sorted({r for g in grants.values() for r in g})
    allowed_cols = {(v.name, r): set(v.columns) for v in plan.views for r in v.roles}
    for name in plan.relations:
        cols = [
            r[0]
            for r in conn.exec_driver_sql(
                "SELECT a.attname FROM pg_catalog.pg_attribute a "
                "WHERE a.attrelid=%s::pg_catalog.regclass AND a.attnum>0 AND NOT a.attisdropped",
                (f'"{SCHEMA}"."{name}"',),
            )
        ]
        for role in revokes:
            for priv in _TABLE_PRIVILEGES.split(","):
                if conn.exec_driver_sql(
                    "SELECT pg_catalog.has_table_privilege(%s,%s::pg_catalog.regclass,%s)",
                    (role, f'"{SCHEMA}"."{name}"', priv),
                ).scalar_one():
                    bad.append(f"{role}:{name}:{priv}")
            for col in cols:
                for priv in ("SELECT", "INSERT", "UPDATE", "REFERENCES"):
                    if conn.exec_driver_sql(
                        "SELECT pg_catalog.has_column_privilege(%s,%s::pg_catalog.regclass,%s,%s)",
                        (role, f'"{SCHEMA}"."{name}"', col, priv),
                    ).scalar_one():
                        bad.append(f"{role}:{name}.{col}:{priv}")
        if (
            plan.revoke_public
            and conn.exec_driver_sql(
                "SELECT 1 FROM pg_catalog.pg_class c, "
                "LATERAL pg_catalog.aclexplode(c.relacl) a "
                "WHERE c.oid=%s::pg_catalog.regclass AND a.grantee=0",
                (f'"{SCHEMA}"."{name}"',),
            ).first()
        ):
            bad.append(f"PUBLIC:{name}")
    # Granted roles hold nothing raw on any schema relation except exact reviewed view columns.
    for role in sorted({r for g in grants.values() for r in g}):
        for rel, kind in conn.exec_driver_sql(
            "SELECT c.relname,c.relkind FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname=%s AND c.relkind IN ('r','p','v','m','f','S')",
            (SCHEMA,),
        ):
            ident = f'"{SCHEMA}"."{rel}"'
            for priv in _TABLE_PRIVILEGES.split(","):
                if kind == "S":
                    continue
                if (
                    priv != "SELECT"
                    and conn.exec_driver_sql(
                        "SELECT pg_catalog.has_table_privilege(%s,%s::pg_catalog.regclass,%s)",
                        (role, ident, priv),
                    ).scalar_one()
                ):
                    bad.append(f"{role}:{rel}:{priv}")
            if conn.exec_driver_sql(
                "SELECT pg_catalog.has_table_privilege(%s,%s::pg_catalog.regclass,'SELECT')",
                (role, ident),
            ).scalar_one():
                bad.append(f"{role}:{rel}:table-wide SELECT")
            for col in conn.exec_driver_sql(
                "SELECT attname FROM pg_catalog.pg_attribute "
                "WHERE attrelid=%s::pg_catalog.regclass AND attnum>0 AND NOT attisdropped",
                (ident,),
            ).scalars():
                has = conn.exec_driver_sql(
                    "SELECT pg_catalog.has_column_privilege("
                    "%s,%s::pg_catalog.regclass,%s,'SELECT')",
                    (role, ident, col),
                ).scalar_one()
                if has and col not in allowed_cols.get((rel, role), set()):
                    bad.append(f"{role}:{rel}.{col}:unreviewed SELECT")
        reviewed = {
            conn.exec_driver_sql(
                "SELECT pg_catalog.to_regprocedure(%s)::oid", (g.signature,)
            ).scalar_one()
            for g in plan.routines
            if role in g.roles
        }
        for oid, ident in conn.exec_driver_sql(
            "SELECT p.oid,p.oid::pg_catalog.regprocedure::text FROM pg_catalog.pg_proc p "
            "JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace "
            "WHERE n.nspname IN (%s,'bam_guard')",
            (SCHEMA,),
        ):
            if ident in REVIEWED_GUARD_HELPERS or oid in reviewed:
                continue
            if conn.exec_driver_sql(
                "SELECT pg_catalog.has_function_privilege(%s,%s::oid,'EXECUTE')", (role, oid)
            ).scalar_one():
                bad.append(f"{role}:{ident}:unreviewed EXECUTE")
    # Effective CREATE (direct, PUBLIC, inherited) for every role touched by the plan, in the
    # domain schema and the trusted helper schema: a recipient could otherwise add wrappers.
    touched = dict.fromkeys([*revokes, *sorted({r for g in grants.values() for r in g})])
    for role in touched:
        for schema in (SCHEMA, "bam_guard"):
            if conn.exec_driver_sql(
                "SELECT pg_catalog.has_schema_privilege(%s,%s,'CREATE')", (role, schema)
            ).scalar_one():
                bad.append(f"{role}:{schema} schema CREATE")
    for owner in plan.default_acl_owners:
        # Any scope (including global defaclnamespace=0) granting a target role or PUBLIC.
        n = conn.exec_driver_sql(
            "SELECT count(*) FROM pg_catalog.pg_default_acl d "
            "JOIN pg_catalog.pg_roles o ON o.oid=d.defaclrole "
            "CROSS JOIN LATERAL pg_catalog.aclexplode(d.defaclacl) a "
            "LEFT JOIN pg_catalog.pg_roles g ON g.oid=a.grantee "
            "WHERE o.rolname=%s AND a.grantee<>d.defaclrole "
            "AND (g.rolname=ANY(%s) OR (a.grantee=0 AND %s))",
            (owner, revokes, plan.revoke_public),
        ).scalar_one()
        if n:
            bad.append(f"{owner}:default ACL path remains")
        if plan.revoke_public:
            # Absence of a global entry means the built-in PUBLIC EXECUTE/USAGE still applies.
            for kind in ("f", "T"):
                have = conn.exec_driver_sql(
                    "SELECT count(*) FROM pg_catalog.pg_default_acl d "
                    "JOIN pg_catalog.pg_roles o ON o.oid=d.defaclrole "
                    "WHERE o.rolname=%s AND d.defaclnamespace=0 AND d.defaclobjtype=%s",
                    (owner, kind),
                ).scalar_one()
                if have != 1:
                    bad.append(f"{owner}:global default {kind} keeps built-in PUBLIC")
    del everyone
    return bad


def audit_privileges(conn: Connection, plan: PrivilegePlan) -> list[str]:
    """Read-only effective-privilege report; empty means plan postconditions hold."""
    validate_plan(plan)
    conn.exec_driver_sql("SET LOCAL search_path=pg_catalog,pg_temp")
    grants: dict[str, set[str]] = {}
    for v in plan.views:
        grants.setdefault("view:" + v.name, set()).update(v.roles)
    for r in plan.routines:
        grants.setdefault("routine:" + r.signature, set()).update(r.roles)
    return _violations(conn, plan, grants)


def apply_privilege_plan(conn: Connection, plan: PrivilegePlan) -> None:
    """Apply in the caller's maintenance transaction; refusal/violation undoes all of it."""
    if conn.dialect.name != "postgresql":
        raise PrivilegePlanError("privilege plans require PostgreSQL")
    allowed = validate_plan(plan)
    conn.exec_driver_sql("SET LOCAL search_path=pg_catalog,pg_temp")
    if (
        conn.exec_driver_sql(
            "SELECT pg_catalog.to_regclass('bam_guard.principal_bindings')"
        ).scalar_one()
        is None
    ):
        raise PrivilegePlanError("protected principal registry required")
    with conn.begin_nested():
        _apply(conn, plan, allowed)
        if audit_privileges(conn, plan):
            raise PrivilegePlanError("postcondition privilege audit failed")


def _apply(
    conn: Connection, plan: PrivilegePlan, allowed: dict[str, frozenset[PrincipalPurpose]]
) -> None:
    owners = set(plan.owners)
    _roles_ok(conn, owners, login=False)
    _roles_ok(conn, set(plan.revoke_roles), login=None)
    live = _live_relations(conn, owners)
    unknown_live = set(live) - KNOWN.keys() - {v.name for v in plan.views}
    if plan.require_full_coverage and unknown_live:
        raise PrivilegePlanError("unclassified live relation present; classify before any change")
    for name in plan.relations:
        entry = live.get(name)
        if entry is None or entry[1] != "r":
            raise PrivilegePlanError("catalogued relation missing or not a plain table")
    # Maintenance serialization: refuse immediately if any touched relation is busy, then hold
    # the locks to transaction end so concurrent view/table DDL cannot invalidate the checks.
    # Routines have no relation lock: owners are trusted and must be drained (attested above).
    if any(live.get(v.name, (0, "", False))[1] != "v" for v in plan.views):
        raise PrivilegePlanError("reviewed view does not exist")
    lockable = [*plan.relations, *(v.name for v in plan.views)]
    conn.exec_driver_sql(
        sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE NOWAIT")
        .format(sql.SQL(",").join(sql.Identifier(SCHEMA, n) for n in lockable))
        .as_string()
    )
    statements: list[str] = []
    grant_roles: set[str] = set()
    policy_cache: dict[str, _Expected] = {}
    for view in plan.views:
        _check_view(conn, view, live)
        _check_bases(conn, live, view.bases, policy_cache)
        _roles_ok(conn, set(view.roles), login=True)
        for role in view.roles:
            if _binding_purposes(conn, role) not in allowed["view:" + view.name]:
                raise PrivilegePlanError("principal purpose may not receive this view")
            grant_roles.add(role)
            cols = sql.SQL(",").join(sql.Identifier(c) for c in view.columns)
            statements.append(
                sql.SQL("GRANT SELECT ({}) ON TABLE {} TO {}")
                .format(cols, sql.Identifier(SCHEMA, view.name), sql.Identifier(role))
                .as_string()
            )
    for routine in plan.routines:
        canonical = _check_routine(conn, routine, owners)
        _check_bases(conn, live, routine.bases, policy_cache)
        _roles_ok(conn, set(routine.roles), login=True)
        statements.append(
            sql.SQL("REVOKE ALL ON FUNCTION {} FROM PUBLIC").format(sql.SQL(canonical)).as_string()
        )
        for role in routine.roles:
            if _binding_purposes(conn, role) not in allowed["routine:" + routine.signature]:
                raise PrivilegePlanError("principal purpose may not receive this routine")
            grant_roles.add(role)
            statements.append(
                sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}")
                .format(sql.SQL(canonical), sql.Identifier(role))
                .as_string()
            )
    for role in sorted(grant_roles):
        statements.append(
            sql.SQL("GRANT USAGE ON SCHEMA {} TO {}")
            .format(sql.Identifier(SCHEMA), sql.Identifier(role))
            .as_string()
        )
    # Revokes first so a stale broad grant cannot survive beside a new narrow one.
    revoke: list[str] = []
    logins = tuple(dict.fromkeys([*plan.revoke_roles, *sorted(grant_roles)]))
    sweep_roles = tuple(dict.fromkeys([*logins, *_reviewed_groups(conn, logins)]))
    for name in plan.relations:
        columns = tuple(
            conn.exec_driver_sql(
                "SELECT attname FROM pg_catalog.pg_attribute WHERE attrelid=%s "
                "AND attnum>0 AND NOT attisdropped ORDER BY attnum",
                (live[name][0],),
            ).scalars()
        )
        revoke += revoke_statements(sweep_roles, name, columns, public=plan.revoke_public)
    # Existing routines keep the built-in PUBLIC EXECUTE until revoked; only within a schema whose
    # every routine is owned by an allowlisted owner (reviewed exposures are re-granted below).
    foreign_routine = conn.exec_driver_sql(
        "SELECT 1 FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace "
        "JOIN pg_catalog.pg_roles r ON r.oid=p.proowner "
        "WHERE n.nspname=%s AND NOT r.rolname=ANY(%s)",
        (SCHEMA, sorted(owners)),
    ).first()
    if foreign_routine is not None:
        raise PrivilegePlanError("schema routine has a non-allowlisted owner")
    function_targets = [sql.Identifier(r) for r in sweep_roles] + (
        [sql.SQL("PUBLIC")] if plan.revoke_public else []
    )
    if function_targets:
        revoke.append(
            sql.SQL("REVOKE ALL ON ALL FUNCTIONS IN SCHEMA {} FROM {}")
            .format(sql.Identifier(SCHEMA), sql.SQL(",").join(function_targets))
            .as_string()
        )
    revoke.append(
        sql.SQL("REVOKE CREATE ON SCHEMA {} FROM {}")
        .format(
            sql.Identifier(SCHEMA),
            sql.SQL(",").join(
                [sql.Identifier(r) for r in sweep_roles]
                + ([sql.SQL("PUBLIC")] if plan.revoke_public else [])
            ),
        )
        .as_string()
        if sweep_roles or plan.revoke_public
        else "SELECT 1"
    )
    for owner in plan.default_acl_owners:
        who = sql.SQL(",").join(
            [sql.Identifier(r) for r in plan.revoke_roles]
            + ([sql.SQL("PUBLIC")] if plan.revoke_public else [])
        )
        if not plan.revoke_roles and not plan.revoke_public:
            continue
        # Global defaults (no IN SCHEMA) carry the built-in PUBLIC EXECUTE/USAGE; a schema-scoped
        # revoke can never remove them, so both scopes are handled for each allowlisted owner.
        for scope in (sql.SQL(""), sql.SQL(" IN SCHEMA {}").format(sql.Identifier(SCHEMA))):
            for kind in ("TABLES", "SEQUENCES", "FUNCTIONS", "TYPES"):
                revoke.append(
                    sql.SQL("ALTER DEFAULT PRIVILEGES FOR ROLE {}{} REVOKE ALL ON {} FROM {}")
                    .format(sql.Identifier(owner), scope, sql.SQL(kind), who)
                    .as_string()
                )
    for statement in [*revoke, *statements]:
        conn.exec_driver_sql(statement, execution_options={"no_parameters": True})
    # Final check after the last statement: definitions still match their approved receipts.
    for view in plan.views:
        if view_receipt(conn, f"{SCHEMA}.{view.name}") != view.receipt_sha256:
            raise PrivilegePlanError("view definition changed during maintenance")
    for routine in plan.routines:
        if routine_receipt(conn, routine.signature) != routine.receipt_sha256:
            raise PrivilegePlanError("routine definition changed during maintenance")
