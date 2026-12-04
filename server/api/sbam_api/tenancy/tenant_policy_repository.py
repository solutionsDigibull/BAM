"""Maintenance-only fixed-principal RLS barrier; no grants, routes or actor authorization.

A restrictive policy ANDs the immutable tenant boundary with every old/new permissive
policy without broadening existing project/owner predicates. Positive identity entry is
opt-in for a separately reviewed fresh policy set; SQL grants and actor guards remain separate.
"""

import re
from dataclasses import dataclass

from psycopg import sql
from sqlalchemy import Connection


@dataclass(frozen=True, slots=True)
class TenantPolicyTarget:
    schema: str
    table: str
    scope_column: str = "tenant_id"

    def __post_init__(self) -> None:
        if any(
            not isinstance(x, str) or re.fullmatch(r"[a-z][a-z0-9_]{0,62}", x) is None
            for x in (self.schema, self.table, self.scope_column)
        ):
            raise ValueError("restricted schema/table/column identifiers required")
        if self.schema.startswith("pg_") or self.schema in {"information_schema", "bam_guard"}:
            raise ValueError("system and protected mapping tables are not tenant domain tables")


def _shape(connection: Connection, target: TenantPolicyTarget) -> tuple[int, str, bool, bool]:
    row = connection.exec_driver_sql(
        "SELECT c.oid,c.relkind,c.relispartition,a.atttypid='pg_catalog.uuid'::regtype "
        "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
        "JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid "
        "WHERE n.nspname=%s AND c.relname=%s AND a.attname=%s "
        "AND a.attnum>0 AND NOT a.attisdropped",
        (target.schema, target.table, target.scope_column),
    ).one_or_none()
    if row is None or row[1] != "r" or row[2] or not row[3]:
        raise ValueError("existing plain nonpartitioned table with UUID scope required")
    return (row[0], row[1], row[2], row[3])


def install_fixed_tenant_policy(
    connection: Connection, target: TenantPolicyTarget, *, positive_entry: bool = False
) -> None:
    """Install atomically in an explicit maintenance transaction after old-writer drain.

    Default installation adds only a restrictive barrier; without an existing permissive
    policy PostgreSQL denies all rows. positive_entry=True requires a separately reviewed
    fresh policy set and refuses ANY existing permissive policy, regardless of command/role.
    This is not actor authorization. Later policy changes need composition review too.

    No production call is authorized by importing this function. Refuse partition/foreign
    tables and existing reserved policy names; do not adopt uncertain partial installation
    or drop old policies. A busy table refuses NOWAIT. An enclosing rollback undoes DDL;
    removing a committed security barrier is a separate reviewed security downgrade.
    """
    if connection.dialect.name != "postgresql":
        raise ValueError("fixed-principal RLS requires PostgreSQL")
    if not isinstance(target, TenantPolicyTarget):
        raise ValueError("explicit tenant policy target required")
    if type(positive_entry) is not bool:
        raise ValueError("explicit boolean positive-entry selection required")
    # Resolve operators/types/functions under trusted namespaces during policy creation.
    connection.exec_driver_sql("SET LOCAL search_path=pg_catalog,pg_temp")
    before = _shape(connection, target)
    helper = connection.exec_driver_sql(
        "SELECT p.prosecdef AND p.provolatile='v' AND r.rolname='bam_guard_owner' "
        "AND NOT r.rolcanlogin AND NOT r.rolsuper AND NOT r.rolbypassrls "
        "AND array_length(p.proconfig,1)=1 "
        "AND replace(p.proconfig[1],' ','')='search_path=pg_catalog,pg_temp' "
        "FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_roles r ON r.oid=p.proowner "
        "WHERE p.oid=pg_catalog.to_regprocedure('bam_guard.tenant_binding()')"
    ).scalar_one_or_none()
    if helper is not True:
        raise ValueError("reviewed protected fixed-principal helper required")
    table = sql.Identifier(target.schema, target.table)
    connection.exec_driver_sql(
        sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE NOWAIT").format(table).as_string()
    )
    if _shape(connection, target) != before:
        raise ValueError("table identity changed before maintenance lock")
    if connection.exec_driver_sql(
        "SELECT 1 FROM pg_catalog.pg_policy WHERE polrelid=%s "
        "AND polname IN ('bam_fixed_scope','bam_fixed_identity')",
        (before[0],),
    ).first():
        raise ValueError("existing fixed policy requires exact upgrade review")
    if (
        positive_entry
        and connection.exec_driver_sql(
            "SELECT 1 FROM pg_catalog.pg_policy WHERE polrelid=%s AND polpermissive",
            (before[0],),
        ).first()
    ):
        raise ValueError("positive identity entry refuses existing permissive policies")
    scope = sql.Identifier(target.scope_column)
    predicate = sql.SQL(
        "({} IS NOT NULL AND {}=" "(SELECT b.tenant_id FROM bam_guard.tenant_binding() b))"
    ).format(scope, scope)
    connection.exec_driver_sql(
        sql.SQL(
            "CREATE POLICY bam_fixed_scope ON {} AS RESTRICTIVE FOR ALL TO PUBLIC "
            "USING ({}) WITH CHECK ({})"
        )
        .format(table, predicate, predicate)
        .as_string()
    )
    if positive_entry:
        connection.exec_driver_sql(
            sql.SQL(
                "CREATE POLICY bam_fixed_identity ON {} AS PERMISSIVE FOR ALL TO PUBLIC "
                "USING (EXISTS(SELECT 1 FROM bam_guard.tenant_binding())) "
                "WITH CHECK (EXISTS(SELECT 1 FROM bam_guard.tenant_binding()))"
            )
            .format(table)
            .as_string()
        )
    connection.exec_driver_sql(
        sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(table).as_string()
    )
    connection.exec_driver_sql(
        sql.SQL("ALTER TABLE {} FORCE ROW LEVEL SECURITY").format(table).as_string()
    )
