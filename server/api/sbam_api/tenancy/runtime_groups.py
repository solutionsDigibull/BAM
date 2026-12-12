"""Shared NOLOGIN runtime privilege groups (one per principal purpose).

Table privileges live on these groups, never on a tenant LOGIN: every table's ACL then stays the
same size however many principals exist. (Granting each login separately made every ACL grow with
the tenant count; at about 1,000 principals the catalog bloated enough that `tenant_binding()`
read ~16,300 buffers per call and at 3,000 PostgreSQL refused the GRANT: "row is too big".)

A login reaches the privileges only through ONE INHERIT-only membership (no SET ROLE), so
`session_user` stays the individual, immutable tenant identity. `bam_guard.runtime_membership_ok`
re-checks on every binding lookup that the login belongs to at most its own purpose's group and that
the group is inert (no LOGIN, no elevated attribute, owns nothing, member of nothing).
"""

from psycopg import sql
from sbam_api.tenancy.exposure_specs import (
    JOB_COLUMNS,
    JOB_EXTRA_COLUMNS,
    PRIVATE_EXTRA_COLUMNS,
    all_exposures,
)
from sbam_api.tenancy.principal_sessions import PrincipalBinding, PrincipalPurpose
from sqlalchemy import Connection

SCHEMA = "sbam"
RUNTIME_GROUP_PREFIX = "bam_rt_"
_GROUP_LOCK = "bam-runtime-groups"


def runtime_group(purpose: PrincipalPurpose) -> str:
    """The shared NOLOGIN privilege group of a purpose. `bam_guard.runtime_membership_ok` enforces
    exactly this name for a login of that purpose, so a login can never inherit another group."""
    return f"{RUNTIME_GROUP_PREFIX}{purpose.value}"


def _grant_binding_helpers(connection: Connection, grantee: sql.Identifier) -> None:
    """The binding helpers every tenant principal must call (barrier policies, session check)."""
    connection.exec_driver_sql(
        sql.SQL("GRANT USAGE ON SCHEMA bam_guard TO {}").format(grantee).as_string()
    )
    for function in ("bam_guard.tenant_binding()", "bam_guard.runtime_membership_ok(oid,text)"):
        connection.exec_driver_sql(
            sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}")
            .format(sql.SQL(function), grantee)
            .as_string()
        )


def _grant_authority_entry_points(connection: Connection, grantee: sql.Identifier) -> None:
    """EXECUTE on the central authority's public entry points (`db/auth_write_sql`), only for the
    purposes that serve requests, and only once the authority is installed. Every function derives
    the caller's tenant from its own binding, so this widens nothing across tenants."""
    from sbam_api.db.auth_write_sql import SIGNATURES

    if connection.exec_driver_sql("SELECT to_regnamespace('bam_auth') IS NOT NULL").scalar_one():
        connection.exec_driver_sql(
            sql.SQL("GRANT USAGE ON SCHEMA bam_auth TO {}").format(grantee).as_string()
        )
        for signature in SIGNATURES:
            connection.exec_driver_sql(
                sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}")
                .format(sql.SQL(signature), grantee)
                .as_string()
            )


def _grant_table_privileges(connection: Connection, grantee: sql.Identifier, purpose: str) -> int:
    """GRANT the reviewed per-table privileges of `purpose` to ONE role (the shared group)."""
    principal = PrincipalPurpose(purpose)
    connection.exec_driver_sql(
        sql.SQL("GRANT USAGE ON SCHEMA {} TO {}")
        .format(sql.Identifier(SCHEMA), grantee)
        .as_string()
    )
    count = 0
    for name, exposure in sorted(all_exposures().items()):
        privileges = exposure.for_purpose(principal)
        if not privileges:
            continue
        connection.exec_driver_sql(
            sql.SQL("GRANT {} ON TABLE {} TO {}")
            .format(
                sql.SQL(", ").join(sql.SQL(p) for p in privileges),
                sql.Identifier(SCHEMA, name),
                grantee,
            )
            .as_string()
        )
        count += 1
    if principal is PrincipalPurpose.JOB:
        for table, (privilege, columns) in JOB_COLUMNS.items():
            connection.exec_driver_sql(
                sql.SQL("GRANT {} ({}) ON TABLE {} TO {}")
                .format(
                    sql.SQL(privilege),
                    sql.SQL(", ").join(sql.Identifier(c) for c in columns),
                    sql.Identifier(SCHEMA, table),
                    grantee,
                )
                .as_string()
            )
    if principal is PrincipalPurpose.JOB:
        for table, grants in JOB_EXTRA_COLUMNS.items():
            for privilege, columns in grants:
                connection.exec_driver_sql(
                    sql.SQL("GRANT {} ({}) ON TABLE {} TO {}")
                    .format(
                        sql.SQL(privilege),
                        sql.SQL(", ").join(sql.Identifier(c) for c in columns),
                        sql.Identifier(SCHEMA, table),
                        grantee,
                    )
                    .as_string()
                )
    if principal is PrincipalPurpose.PRIVATE:
        for table, grants in PRIVATE_EXTRA_COLUMNS.items():
            for privilege, columns in grants:
                connection.exec_driver_sql(
                    sql.SQL("GRANT {} ({}) ON TABLE {} TO {}")
                    .format(
                        sql.SQL(privilege),
                        sql.SQL(", ").join(sql.Identifier(c) for c in columns),
                        sql.Identifier(SCHEMA, table),
                        grantee,
                    )
                    .as_string()
                )
    if principal is PrincipalPurpose.COMMAND:
        # The ordered authority guard takes the tenant row FOR SHARE, which PostgreSQL gates on a
        # column UPDATE privilege. One harmless audit column only: the row stays unchangeable.
        connection.exec_driver_sql(
            sql.SQL("GRANT UPDATE (updated_at) ON TABLE {} TO {}")
            .format(sql.Identifier(SCHEMA, "tenants"), grantee)
            .as_string()
        )
    _grant_binding_helpers(connection, grantee)
    if principal in (PrincipalPurpose.READ, PrincipalPurpose.COMMAND):
        _grant_authority_entry_points(connection, grantee)
    return count


def _group_state(
    connection: Connection, group: str, purpose: PrincipalPurpose
) -> tuple[bool, bool]:
    """What THIS DATABASE already granted the group. Roles are cluster-wide but privileges are per
    database, so a group created for another database must not look "already set up" here."""
    helpers = bool(
        connection.exec_driver_sql(
            "SELECT pg_catalog.has_function_privilege(%s,'bam_guard.tenant_binding()','EXECUTE')",
            (group,),
        ).scalar_one()
    )
    probe = next(
        (
            (name, privileges[0])
            for name, exposure in sorted(all_exposures().items())
            if (privileges := exposure.for_purpose(purpose))
        ),
        None,
    )
    if probe is None:
        return helpers, helpers
    exists = connection.exec_driver_sql(
        "SELECT to_regclass(%s) IS NOT NULL", (f"{SCHEMA}.{probe[0]}",)
    ).scalar_one()
    tables = bool(
        exists
        and connection.exec_driver_sql(
            "SELECT pg_catalog.has_table_privilege(%s,%s,%s)",
            (group, f"{SCHEMA}.{probe[0]}", probe[1]),
        ).scalar_one()
    )
    return helpers, helpers and tables


def ensure_runtime_group(
    connection: Connection,
    purpose: PrincipalPurpose,
    *,
    tables: bool = True,
    reapply: bool = False,
) -> str:
    """Create the purpose's shared NOLOGIN group and give it the reviewed privileges ONCE.

    Table privileges live on this group, never on a tenant login: every table's ACL stays the same
    size however many principals exist (granting each login separately made each ACL grow with the
    tenant count until PostgreSQL's catalog-row limit stopped provisioning). Logins reach the
    privileges only through an INHERIT-only membership. `reapply=True` re-grants after the exposure
    specs change (GRANT is idempotent)."""
    name = runtime_group(purpose)
    connection.exec_driver_sql(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (_GROUP_LOCK,)
    )
    exists = connection.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname=%s", (name,)).first()
    if exists is None:
        connection.exec_driver_sql(
            sql.SQL(
                "CREATE ROLE {} NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE "
                "NOREPLICATION NOBYPASSRLS"
            )
            .format(sql.Identifier(name))
            .as_string()
        )
    helpers_ok, tables_ok = _group_state(connection, name, purpose)
    if tables and (reapply or not tables_ok):
        _grant_table_privileges(connection, sql.Identifier(name), purpose.value)
    elif not helpers_ok:
        # binding helpers only (schemas without the full table catalogue, e.g. focused fixtures)
        _grant_binding_helpers(connection, sql.Identifier(name))
    return name


def enroll_login(connection: Connection, binding: PrincipalBinding, *, tables: bool = True) -> None:
    """Make the LOGIN a member of its purpose's group: INHERIT (privileges flow), not SET."""
    group = ensure_runtime_group(connection, binding.purpose, tables=tables)
    connection.exec_driver_sql(
        sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET FALSE")
        .format(sql.Identifier(group), sql.Identifier(binding.login))
        .as_string()
    )


def exposure_count(purpose: PrincipalPurpose) -> int:
    return sum(1 for e in all_exposures().values() if e.for_purpose(purpose))


def convert_logins_to_groups(connection: Connection) -> int:
    """One-time, idempotent conversion of an environment provisioned the OLD way (privileges granted
    to every tenant login) to the shared-group model. Run by the database owner in one transaction.

    For each registered principal: enroll it in its purpose's group (privileges are now inherited),
    then revoke every privilege granted to the login directly (table, column, schema and binding
    helper), so its ACL entries disappear and table ACLs shrink back to a constant size. A login
    keeps exactly the same effective privileges, so a conversion changes no tenant's access. Nothing
    is created for an unregistered role and no registry row is touched."""
    rows = connection.exec_driver_sql(
        "SELECT role_name, purpose FROM bam_guard.principal_bindings ORDER BY role_name"
    ).all()
    for purpose in {PrincipalPurpose(str(r[1])) for r in rows}:
        ensure_runtime_group(connection, purpose, tables=True)
    for login, purpose_text in rows:
        who = sql.Identifier(str(login))
        group = sql.Identifier(runtime_group(PrincipalPurpose(str(purpose_text))))
        connection.exec_driver_sql(
            sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET FALSE").format(group, who).as_string()
        )
        for statement in (
            "REVOKE ALL ON ALL TABLES IN SCHEMA {schema} FROM {who}",
            "REVOKE ALL ON SCHEMA {schema} FROM {who}",
            "REVOKE ALL ON SCHEMA bam_guard FROM {who}",
            "REVOKE ALL ON FUNCTION bam_guard.tenant_binding() FROM {who}",
        ):
            connection.exec_driver_sql(
                sql.SQL(statement).format(schema=sql.Identifier(SCHEMA), who=who).as_string()
            )
    return len(rows)
