"""Disabled maintenance batch: reviewed catalogue targets, no grants or positive entry.

The caller owns the maintenance transaction, approval and actual old-writer drain. A
reference/attestation is not proof of that drain and exposes no runtime/customer authority.
"""

import hashlib
import json
import re
from dataclasses import dataclass, replace

from psycopg import sql
from sbam_api.tenancy.policy_catalog import Gate, policy_for
from sbam_api.tenancy.tenant_policy_repository import (
    TenantPolicyTarget,
    install_fixed_tenant_policy,
)
from sqlalchemy import Connection


@dataclass(frozen=True, slots=True)
class TenantBarrierBatch:
    database: str
    database_oid: int
    targets: tuple[TenantPolicyTarget, ...]
    fingerprint: str
    review_reference: str = ""
    writers_drained: bool = False
    deny_all_acknowledged: tuple[TenantPolicyTarget, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.database, str) or not self.database:
            raise ValueError("exact database name required")
        if type(self.database_oid) is not int or self.database_oid <= 0:
            raise ValueError("exact database OID required")
        if not isinstance(self.targets, tuple) or not 1 <= len(self.targets) <= 8:
            raise ValueError("explicit batch of one to eight tables required")
        if any(not isinstance(t, TenantPolicyTarget) for t in self.targets):
            raise ValueError("explicit table targets required")
        names = [(t.schema, t.table) for t in self.targets]
        if names != sorted(set(names)):
            raise ValueError("distinct targets in canonical schema/table order required")
        if not isinstance(self.deny_all_acknowledged, tuple) or any(
            not isinstance(t, TenantPolicyTarget) for t in self.deny_all_acknowledged
        ):
            raise ValueError("explicit per-table deny-all acknowledgements required")
        acknowledgements = [(t.schema, t.table, t.scope_column) for t in self.deny_all_acknowledged]
        if acknowledgements != sorted(set(acknowledgements)) or not set(
            self.deny_all_acknowledged
        ).issubset(self.targets):
            raise ValueError("distinct canonical deny-all acknowledgements must name batch targets")
        for target in self.targets:
            policy = policy_for(target.schema, target.table)
            if (
                Gate.TENANT_BARRIER not in policy.gates
                or target.scope_column != policy.tenant_locator
            ):
                raise ValueError("target is not an approved tenant-barrier domain")
        if re.fullmatch(r"[a-f0-9]{64}", self.fingerprint) is None:
            raise ValueError("exact prepared metadata fingerprint required")
        if type(self.writers_drained) is not bool:
            raise ValueError("explicit drain attestation required")
        if not isinstance(self.review_reference, str) or len(self.review_reference) > 128:
            raise ValueError("bounded nonsecret review reference required")


def _require_transaction(connection: Connection) -> None:
    if connection.dialect.name != "postgresql" or not connection.in_transaction():
        raise ValueError("explicit PostgreSQL maintenance transaction required")


def _database(connection: Connection) -> tuple[str, int]:
    row = connection.exec_driver_sql(
        "SELECT d.datname,d.oid,session_user=current_user FROM pg_catalog.pg_database d "
        "WHERE d.datname=pg_catalog.current_database()"
    ).one()
    if not row[2]:
        raise ValueError("maintenance must use its authenticated SQL principal")
    return str(row[0]), int(row[1])


def _fingerprint(
    connection: Connection,
    targets: tuple[TenantPolicyTarget, ...],
    deny_all_acknowledged: tuple[TenantPolicyTarget, ...],
) -> str:
    evidence: list[object] = []
    for target in targets:
        row = connection.exec_driver_sql(
            "SELECT c.oid,n.oid,c.relowner,c.relkind,c.relispartition,c.relpersistence,"
            "c.relrowsecurity,c.relforcerowsecurity,a.attnum,a.attnotnull,"
            "a.atttypid='pg_catalog.uuid'::regtype,r.rolcanlogin,r.rolsuper,r.rolbypassrls,"
            "r.rolcreaterole,r.rolcreatedb,r.rolreplication,"
            "EXISTS(SELECT 1 FROM pg_catalog.pg_auth_members m WHERE m.member=r.oid),"
            "EXISTS(SELECT 1 FROM pg_catalog.pg_auth_members m WHERE m.roleid=r.oid),"
            "EXISTS(SELECT 1 FROM pg_catalog.pg_inherits i "
            "WHERE i.inhrelid=c.oid OR i.inhparent=c.oid),r.rolname "
            "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
            "JOIN pg_catalog.pg_roles r ON r.oid=c.relowner "
            "JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid "
            "WHERE n.nspname=%s AND c.relname=%s AND a.attname=%s "
            "AND a.attnum>0 AND NOT a.attisdropped",
            (target.schema, target.table, target.scope_column),
        ).one_or_none()
        if (
            row is None
            or row[3] != "r"
            or row[4]
            or row[5] != "p"
            or not row[10]
            or any(row[11:-1])
            or row[-1] == "bam_guard_owner"
        ):
            raise ValueError("plain UUID-scoped table with safe NOLOGIN owner required")
        policies = connection.exec_driver_sql(
            "SELECT p.polname,p.polcmd,p.polpermissive,p.polroles::text,"
            "encode(sha256(convert_to(pg_catalog.pg_get_expr(p.polqual,p.polrelid),'UTF8')),'hex'),"
            "encode(sha256(convert_to("
            "pg_catalog.pg_get_expr(p.polwithcheck,p.polrelid),'UTF8')),'hex') "
            "FROM pg_catalog.pg_policy p WHERE p.polrelid=%s ORDER BY p.polname",
            (row[0],),
        ).all()
        if any(p[0] in {"bam_fixed_scope", "bam_fixed_identity"} for p in policies):
            raise ValueError("existing fixed policy requires separate exact upgrade review")
        if not any(p[2] for p in policies) and target not in deny_all_acknowledged:
            raise ValueError(
                "table without permissive policy needs explicit deny-all acknowledgement"
            )
        evidence.append(
            [
                target.schema,
                target.table,
                target.scope_column,
                list(row),
                [list(p) for p in policies],
            ]
        )
    payload = [
        [(t.schema, t.table, t.scope_column) for t in deny_all_acknowledged],
        evidence,
    ]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def prepare_tenant_barrier_batch(
    connection: Connection,
    targets: tuple[TenantPolicyTarget, ...],
    *,
    deny_all_acknowledged: tuple[TenantPolicyTarget, ...] = (),
) -> TenantBarrierBatch:
    """Metadata-only review input, never a rollout authorization or stored secret."""
    _require_transaction(connection)
    previous = connection.exec_driver_sql(
        "SELECT pg_catalog.current_setting('search_path')"
    ).scalar_one()
    with connection.begin_nested():
        connection.exec_driver_sql("SET LOCAL search_path=pg_catalog,pg_temp")
        database, oid = _database(connection)
        # Validate class/ordering before issuing per-target catalog queries.
        batch = TenantBarrierBatch(
            database, oid, targets, "0" * 64, deny_all_acknowledged=deny_all_acknowledged
        )
        prepared = replace(
            batch, fingerprint=_fingerprint(connection, targets, deny_all_acknowledged)
        )
        connection.exec_driver_sql(
            "SELECT pg_catalog.set_config('search_path',%s,true)", (previous,)
        )
    return prepared


def apply_tenant_barrier_batch(connection: Connection, batch: TenantBarrierBatch) -> None:
    """All-or-nothing within caller transaction; no hidden commit, repair or policy adoption.

    Actual fleet drain and source/operator approval are external prerequisites. The batch
    only adds restrictive barriers. Existing permissive actor/project predicates survive;
    tables with no permissive predicate stay deny-all. It grants nothing and skips no table.
    """
    if (
        not isinstance(batch, TenantBarrierBatch)
        or not batch.writers_drained
        or not batch.review_reference.strip()
    ):
        raise ValueError("reviewed batch and explicit old-writer drain attestation required")
    _require_transaction(connection)
    settings = ("lock_timeout", "statement_timeout", "search_path")
    previous = connection.exec_driver_sql(
        "SELECT pg_catalog.current_setting('lock_timeout'),"
        "pg_catalog.current_setting('statement_timeout'),pg_catalog.current_setting('search_path')"
    ).one()
    with connection.begin_nested():
        connection.exec_driver_sql("SET LOCAL search_path=pg_catalog,pg_temp")
        connection.exec_driver_sql("SET LOCAL lock_timeout='1s'")
        connection.exec_driver_sql("SET LOCAL statement_timeout='15s'")
        if _database(connection) != (batch.database, batch.database_oid):
            raise ValueError("prepared database identity differs")
        # Acquire every target before modifying any. Canonical order is maintenance-only;
        # it is not a claim of conformance by existing business/FK/trigger writers.
        for target in batch.targets:
            connection.exec_driver_sql(
                sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE NOWAIT")
                .format(sql.Identifier(target.schema, target.table))
                .as_string()
            )
        if (
            _fingerprint(connection, batch.targets, batch.deny_all_acknowledged)
            != batch.fingerprint
        ):
            raise ValueError("reviewed table/owner/policy metadata changed")
        for target in batch.targets:
            install_fixed_tenant_policy(connection, target)  # restrictive-only default
        # SET LOCAL survives RELEASE SAVEPOINT. Restore caller settings on success;
        # on any refusal the savepoint rollback restores its entry settings instead.
        for name, value in zip(settings, previous, strict=True):
            connection.exec_driver_sql("SELECT pg_catalog.set_config(%s,%s,true)", (name, value))
