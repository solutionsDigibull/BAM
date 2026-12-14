"""Explicit maintenance-only catalog preflight; no credentials, user rows or activation.

One fresh connection, one read-only repeatable-read snapshot, one database. Other database
names are discovery metadata, never proof their catalogs/data/backups were inspected.
Function/default/index/policy expressions are fingerprinted inside PostgreSQL rather than
exported: a carelessly embedded secret in DDL must not become a catalog report body.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import Connection

_QUERIES = {
    "connection": """SELECT current_database() AS database,session_user AS authenticated_role,
        current_user AS execution_role,current_setting('server_version_num') AS server_version,
        current_setting('transaction_read_only') AS transaction_read_only,
        current_setting('transaction_isolation') AS transaction_isolation,
        current_setting('search_path') AS search_path,
        current_setting('row_security') AS row_security,
        clock_timestamp() AS observed_at,pg_current_snapshot()::text AS snapshot""",
    "database_scopes": """SELECT d.oid,d.datname AS database,r.rolname AS owner,
        d.datallowconn,d.datistemplate,
        pg_catalog.has_database_privilege(session_user,d.oid,'CONNECT') AS can_connect
        FROM pg_catalog.pg_database d JOIN pg_catalog.pg_roles r ON r.oid=d.datdba
        ORDER BY d.datname""",
    "roles": """SELECT r.oid,r.rolname,r.rolsuper,r.rolinherit,r.rolcreaterole,
        r.rolcreatedb,r.rolcanlogin,r.rolreplication,r.rolbypassrls,r.rolconnlimit,
        r.rolvaliduntil::text AS rolvaliduntil,
        ARRAY(SELECT x FROM unnest(r.rolconfig) x WHERE x LIKE 'search_path=%') AS search_path
        FROM pg_catalog.pg_roles r ORDER BY r.rolname""",
    "memberships": """SELECT roleid,member,grantor,admin_option,inherit_option,set_option
        FROM pg_catalog.pg_auth_members ORDER BY roleid,member,grantor""",
    "schemas": """SELECT n.oid,n.nspname,r.rolname AS owner,n.nspacl::text AS explicit_acl
        FROM pg_catalog.pg_namespace n JOIN pg_catalog.pg_roles r ON r.oid=n.nspowner
        WHERE n.nspname NOT IN ('pg_catalog','information_schema')
        AND n.nspname !~ '^pg_(toast|temp)' ORDER BY n.nspname""",
    "relations": """SELECT c.oid,n.nspname AS schema,c.relname,r.rolname AS owner,c.relkind,
        c.relrowsecurity,c.relforcerowsecurity,c.relispartition,c.relpersistence,
        c.relacl::text AS explicit_acl,
        ARRAY(SELECT x FROM unnest(c.reloptions) x
          WHERE x LIKE 'security_invoker=%' OR x LIKE 'security_barrier=%') AS security_options
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_catalog.pg_roles r ON r.oid=c.relowner
        WHERE n.nspname NOT IN ('pg_catalog','information_schema')
        AND n.nspname !~ '^pg_(toast|temp)' AND c.relkind IN ('r','p','v','m','S','f')
        ORDER BY n.nspname,c.relname""",
    "columns": """SELECT c.oid AS relation_oid,a.attnum,a.attname,
        pg_catalog.format_type(a.atttypid,a.atttypmod) AS type,a.attnotnull,
        a.attidentity,a.attgenerated,a.attacl::text AS explicit_acl
        FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid=a.attrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname NOT IN ('pg_catalog','information_schema')
        AND n.nspname !~ '^pg_(toast|temp)' AND a.attnum>0 AND NOT a.attisdropped
        AND c.relkind IN ('r','p','v','m','f') ORDER BY c.oid,a.attnum""",
    "policies": """SELECT p.oid,p.polrelid AS relation_oid,p.polname,p.polcmd,
        p.polpermissive,p.polroles,
        encode(sha256(convert_to(pg_get_expr(p.polqual,p.polrelid),'UTF8')),'hex') AS using_sha256,
        encode(sha256(convert_to(pg_get_expr(p.polwithcheck,p.polrelid),'UTF8')),'hex')
          AS check_sha256
        FROM pg_catalog.pg_policy p JOIN pg_catalog.pg_class c ON c.oid=p.polrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname NOT IN ('pg_catalog','information_schema')
        AND n.nspname !~ '^pg_(toast|temp)' ORDER BY p.polrelid,p.polname""",
    "constraints": """SELECT k.oid,k.conname,k.contype,k.conrelid AS relation_oid,
        k.confrelid AS referenced_relation_oid,k.conkey,k.confkey,k.convalidated,
        k.condeferrable,k.condeferred,k.confupdtype,k.confdeltype,k.confmatchtype,
        encode(sha256(convert_to(pg_get_constraintdef(k.oid),'UTF8')),'hex') AS definition_sha256
        FROM pg_catalog.pg_constraint k JOIN pg_catalog.pg_namespace n ON n.oid=k.connamespace
        WHERE n.nspname NOT IN ('pg_catalog','information_schema')
        AND n.nspname !~ '^pg_(toast|temp)' ORDER BY k.conrelid,k.conname""",
    "indexes": """SELECT i.indexrelid,i.indrelid AS relation_oid,i.indisunique,
        i.indisprimary,i.indisvalid,i.indisready,i.indislive,i.indnullsnotdistinct,
        i.indkey::text AS indexed_attributes,
        encode(sha256(convert_to(pg_get_indexdef(i.indexrelid),'UTF8')),'hex') AS definition_sha256
        FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class c ON c.oid=i.indrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname NOT IN ('pg_catalog','information_schema')
        AND n.nspname !~ '^pg_(toast|temp)' ORDER BY i.indrelid,i.indexrelid""",
    "routines": """SELECT p.oid,n.nspname AS schema,p.proname,p.prokind,
        r.rolname AS owner,p.prosecdef,p.proleakproof,p.provolatile,p.proparallel,
        pg_get_function_identity_arguments(p.oid) AS identity_arguments,
        p.proacl::text AS explicit_acl,
        ARRAY(SELECT x FROM unnest(p.proconfig) x WHERE x LIKE 'search_path=%') AS search_path,
        ARRAY(SELECT split_part(x,'=',1) FROM unnest(p.proconfig) x) AS setting_names,
        encode(sha256(convert_to(p.prosrc,'UTF8')),'hex') AS source_sha256
        FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
        JOIN pg_catalog.pg_roles r ON r.oid=p.proowner
        WHERE n.nspname NOT IN ('pg_catalog','information_schema')
        AND n.nspname !~ '^pg_(toast|temp)' ORDER BY n.nspname,p.proname,p.oid""",
    "triggers": """SELECT t.oid,t.tgrelid AS relation_oid,t.tgname,t.tgenabled,t.tgisinternal,
        t.tgfoid AS routine_oid,t.tgtype,t.tgconstraint,t.tgdeferrable,t.tginitdeferred,
        encode(sha256(convert_to(pg_get_triggerdef(t.oid),'UTF8')),'hex') AS definition_sha256
        FROM pg_catalog.pg_trigger t JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname NOT IN ('pg_catalog','information_schema')
        AND n.nspname !~ '^pg_(toast|temp)' ORDER BY t.tgrelid,t.tgname""",
    "view_definitions": """SELECT c.oid AS relation_oid,
        encode(sha256(convert_to(pg_get_viewdef(c.oid,true),'UTF8')),'hex') AS definition_sha256
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE c.relkind IN ('v','m') AND n.nspname NOT IN ('pg_catalog','information_schema')
        AND n.nspname !~ '^pg_(toast|temp)' ORDER BY c.oid""",
    "rewrite_dependencies": """SELECT DISTINCT rw.ev_class AS relation_oid,
        d.refclassid::regclass::text AS referenced_catalog,d.refobjid AS referenced_oid,
        d.refobjsubid AS referenced_attribute,d.deptype
        FROM pg_catalog.pg_rewrite rw JOIN pg_catalog.pg_class c ON c.oid=rw.ev_class
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_catalog.pg_depend d ON d.classid='pg_catalog.pg_rewrite'::regclass
         AND d.objid=rw.oid
        WHERE n.nspname NOT IN ('pg_catalog','information_schema')
        AND n.nspname !~ '^pg_(toast|temp)'
        ORDER BY rw.ev_class,referenced_catalog,referenced_oid,referenced_attribute,d.deptype""",
    "inheritance": """SELECT i.inhrelid AS child_oid,i.inhparent AS parent_oid,i.inhseqno
        FROM pg_catalog.pg_inherits i JOIN pg_catalog.pg_class c ON c.oid=i.inhrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname NOT IN ('pg_catalog','information_schema')
        AND n.nspname !~ '^pg_(toast|temp)' ORDER BY i.inhrelid,i.inhseqno""",
    "extensions": """SELECT e.oid,e.extname,r.rolname AS owner,n.nspname AS schema,
        e.extrelocatable,e.extversion
        FROM pg_catalog.pg_extension e JOIN pg_catalog.pg_roles r ON r.oid=e.extowner
        JOIN pg_catalog.pg_namespace n ON n.oid=e.extnamespace ORDER BY e.extname""",
    "default_acls": """SELECT d.oid,d.defaclrole,r.rolname AS owner,d.defaclnamespace,
        n.nspname AS schema,d.defaclobjtype,d.defaclacl::text AS explicit_acl
        FROM pg_catalog.pg_default_acl d JOIN pg_catalog.pg_roles r ON r.oid=d.defaclrole
        LEFT JOIN pg_catalog.pg_namespace n ON n.oid=d.defaclnamespace ORDER BY d.oid""",
}


def _encode(value: object) -> str:
    if isinstance(value, date | datetime):
        return value.isoformat()
    raise TypeError("unexpected catalog value type")


@dataclass(frozen=True, slots=True)
class CatalogSnapshot:
    """Immutable JSON bytes and integrity checksum; checksum is NOT approval/signature."""

    json_text: str
    sha256: str

    def decode(self) -> dict[str, Any]:
        value: dict[str, Any] = json.loads(self.json_text)
        return value


def collect_catalog(connection: Connection) -> CatalogSnapshot:
    """No live connection acquisition, environment lookup, commits or source body exports.

    Refuse active caller transactions instead of committing/rolling back their work. A
    fresh approved maintenance connection is required, not a guarded tenant request pool.
    PostgreSQL16+ is this collector's tested catalog contract. Failure aborts the entire
    report; never label incomplete/inaccessible catalogs as empty or production PASS.
    """
    if connection.dialect.name != "postgresql":
        raise ValueError("catalog preflight requires PostgreSQL")
    if connection.in_transaction():
        raise ValueError("fresh connection without a caller transaction required")
    data: dict[str, Any] = {}
    with connection.begin():
        connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        connection.exec_driver_sql("SET LOCAL statement_timeout='15s'")
        connection.exec_driver_sql("SET LOCAL lock_timeout='1s'")
        caller_search_path = connection.exec_driver_sql(
            "SELECT pg_catalog.current_setting('search_path')"
        ).scalar_one()
        connection.exec_driver_sql("SET LOCAL search_path=pg_catalog")
        for name, query in _QUERIES.items():
            data[name] = [
                dict(row)
                for row in connection.exec_driver_sql(
                    query, execution_options={"no_parameters": True}
                )
                .mappings()
                .all()
            ]
        data["connection"][0]["caller_search_path"] = caller_search_path
        if int(data["connection"][0]["server_version"]) < 160000:
            raise ValueError("PostgreSQL16 catalog required")
    data["scope"] = {
        "database": data["connection"][0]["database"],
        "other_database_catalogs": "NOT QUERIED; each requires separate authorization/connection",
        "relations": "non-system schemas; system/toast/temporary schemas excluded",
        "secrets_customer_rows_function_bodies": "NOT SELECTED",
        "constraint_index_policy_routine_view_trigger_definitions": "server-side fingerprints only",
        "approval_production_isolation_or_capacity": "NOT ESTABLISHED BY THIS SNAPSHOT",
    }
    payload = json.dumps(data, default=_encode, sort_keys=True, separators=(",", ":"))
    return CatalogSnapshot(payload, hashlib.sha256(payload.encode()).hexdigest())
