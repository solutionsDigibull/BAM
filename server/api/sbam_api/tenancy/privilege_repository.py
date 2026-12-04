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

import re
import uuid
from dataclasses import dataclass
from enum import StrEnum

from psycopg import sql
from sbam_api.tenancy.policy_catalog import (
    CATALOG,
    SCHEMA,
    Classification,
    Gate,
    RelationPolicy,
    policy_for,
)
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_api.tenancy.tenant_policy_repository import TenantPolicyTarget
from sqlalchemy import Connection

_IDENT = re.compile(r"[a-z][a-z0-9_]{0,62}")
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


@dataclass(frozen=True, slots=True)
class RoutineGrant:
    signature: str  # exact `schema.name(argtypes)`; one overload only
    bases: tuple[str, ...]
    roles: tuple[str, ...]
    access: RoutineAccess
    actor_contract: str | None = None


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
        if _needs_actor(bases, None):
            _contract(view.actor_contract)
        out["view:" + view.name] = _exposure_purposes(bases, None)
    for routine in plan.routines:
        match = _SIGNATURE.fullmatch(routine.signature)
        if match is None or match["schema"] != SCHEMA or not routine.roles:
            raise PrivilegePlanError("exact reviewed sbam routine signature required")
        if not isinstance(routine.access, RoutineAccess):
            raise PrivilegePlanError("reviewed routine access kind required")
        bases = _bases(routine.bases)
        if _needs_actor(bases, routine.access):
            _contract(routine.actor_contract)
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


def _roles_ok(conn: Connection, names: set[str], *, login: bool | None) -> dict[str, int]:
    found: dict[str, int] = {}
    for name in sorted(names):
        row = conn.exec_driver_sql(
            "SELECT r.oid,r.rolcanlogin,(r.rolsuper OR r.rolbypassrls OR r.rolcreaterole "
            "OR r.rolcreatedb OR r.rolreplication),"
            "EXISTS(SELECT 1 FROM pg_catalog.pg_auth_members m WHERE m.member=r.oid),"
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
    deps = {
        r[0]
        for r in conn.exec_driver_sql(
            "SELECT DISTINCT c.relname FROM pg_catalog.pg_rewrite rw "
            "JOIN pg_catalog.pg_depend d ON d.objid=rw.oid "
            "AND d.classid='pg_catalog.pg_rewrite'::regclass "
            "AND d.refclassid='pg_catalog.pg_class'::regclass "
            "JOIN pg_catalog.pg_class c ON c.oid=d.refobjid "
            "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
            "WHERE rw.ev_class=%s AND d.refobjid<>%s AND n.nspname=%s",
            (entry[0], entry[0], SCHEMA),
        )
    }
    if deps != set(view.bases):
        raise PrivilegePlanError("view dependencies differ from reviewed base relations")
    _require_barrier(live, [policy_for(SCHEMA, b) for b in view.bases])


def _require_barrier(live: dict[str, tuple[int, str, bool]], bases: list[RelationPolicy]) -> None:
    for base in bases:
        if Gate.TENANT_BARRIER in base.gates and not live.get(base.table, (0, "", False))[2]:
            raise PrivilegePlanError("base relation lacks ENABLE+FORCE RLS barrier")


def _check_barrier_policies(conn: Connection, oid: int) -> None:
    n = conn.exec_driver_sql(
        "SELECT count(*) FROM pg_catalog.pg_policy WHERE polrelid=%s AND "
        "((polname='bam_fixed_scope' AND NOT polpermissive) OR "
        "(polname='bam_fixed_identity' AND polpermissive))",
        (oid,),
    ).scalar_one()
    if n != 2:
        raise PrivilegePlanError("fixed tenant barrier policies missing on base relation")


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
            if ident == "bam_guard.tenant_binding()" or oid in reviewed:
                continue
            if conn.exec_driver_sql(
                "SELECT pg_catalog.has_function_privilege(%s,%s::oid,'EXECUTE')", (role, oid)
            ).scalar_one():
                bad.append(f"{role}:{ident}:unreviewed EXECUTE")
    for role in revokes:
        if conn.exec_driver_sql(
            "SELECT pg_catalog.has_schema_privilege(%s,%s,'CREATE')", (role, SCHEMA)
        ).scalar_one():
            bad.append(f"{role}:schema CREATE")
    for owner in plan.default_acl_owners:
        n = conn.exec_driver_sql(
            "SELECT count(*) FROM pg_catalog.pg_default_acl d "
            "JOIN pg_catalog.pg_roles o ON o.oid=d.defaclrole "
            "JOIN pg_catalog.pg_namespace s ON s.oid=d.defaclnamespace "
            "CROSS JOIN LATERAL pg_catalog.aclexplode(d.defaclacl) a "
            "LEFT JOIN pg_catalog.pg_roles g ON g.oid=a.grantee "
            "WHERE o.rolname=%s AND s.nspname=%s AND a.grantee<>d.defaclrole "
            "AND (g.rolname=ANY(%s) OR (a.grantee=0 AND %s))",
            (owner, SCHEMA, revokes, plan.revoke_public),
        ).scalar_one()
        if n:
            bad.append(f"{owner}:default ACL path remains")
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
    unknown_live = set(live) - CATALOG.keys() - {v.name for v in plan.views}
    if plan.require_full_coverage and unknown_live:
        raise PrivilegePlanError("unclassified live relation present; classify before any change")
    for name in plan.relations:
        entry = live.get(name)
        if entry is None or entry[1] != "r":
            raise PrivilegePlanError("catalogued relation missing or not a plain table")
    statements: list[str] = []
    grant_roles: set[str] = set()
    for view in plan.views:
        _check_view(conn, view, live)
        for base in view.bases:
            if Gate.TENANT_BARRIER in policy_for(SCHEMA, base).gates:
                _check_barrier_policies(conn, live[base][0])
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
    sweep_roles = tuple(dict.fromkeys([*plan.revoke_roles, *sorted(grant_roles)]))
    for name in plan.relations:
        columns = tuple(
            conn.exec_driver_sql(
                "SELECT attname FROM pg_catalog.pg_attribute WHERE attrelid=%s "
                "AND attnum>0 AND NOT attisdropped ORDER BY attnum",
                (live[name][0],),
            ).scalars()
        )
        revoke += revoke_statements(sweep_roles, name, columns, public=plan.revoke_public)
    revoke.append(
        sql.SQL("REVOKE CREATE ON SCHEMA {} FROM {}")
        .format(
            sql.Identifier(SCHEMA),
            sql.SQL(",").join(
                [sql.Identifier(r) for r in plan.revoke_roles]
                + ([sql.SQL("PUBLIC")] if plan.revoke_public else [])
            ),
        )
        .as_string()
        if plan.revoke_roles or plan.revoke_public
        else "SELECT 1"
    )
    for owner in plan.default_acl_owners:
        who = sql.SQL(",").join(
            [sql.Identifier(r) for r in plan.revoke_roles]
            + ([sql.SQL("PUBLIC")] if plan.revoke_public else [])
        )
        if not plan.revoke_roles and not plan.revoke_public:
            continue
        for kind in ("TABLES", "SEQUENCES", "FUNCTIONS"):
            revoke.append(
                sql.SQL(
                    "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} REVOKE ALL ON {} FROM {}"
                )
                .format(sql.Identifier(owner), sql.Identifier(SCHEMA), sql.SQL(kind), who)
                .as_string()
            )
    for statement in [*revoke, *statements]:
        conn.exec_driver_sql(statement, execution_options={"no_parameters": True})
