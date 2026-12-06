"""Maintenance-side provisioning of fixed tenant LOGINs, exposure grants and barriers (M4).

Runs ONLY with an explicit maintenance connection (never an application runtime identity) in a
disposable or separately approved environment; nothing here is called at application startup.

* `install_barriers`: ENABLE+FORCE restrictive tenant-scope RLS on every barrier-capable catalogue
  table (positive identity entry where no permissive policy exists; the two legacy GUC-policy tables
  keep their old permissive policy ANDed with the new restrictive barrier until the reviewed
  replacement below).
* `provision_principal`: create one NOLOGIN-by-default-safe LOGIN, set a random SCRAM password,
  register the immutable mapping, grant exactly the reviewed exposure for its purpose.
* `write_local_routing`: the trusted 0600 JSON + per-LOGIN 0600 secret files read by
  `tenancy.runtime.FileRoutingConfig` (local/disposable delivery adapter).
"""

import json
import secrets
import uuid
from datetime import datetime
from pathlib import Path

from psycopg import sql
from sbam_api.tenancy.exposure_specs import JOB_COLUMNS, all_exposures
from sbam_api.tenancy.policy_catalog import barrier_targets
from sbam_api.tenancy.principal_registry import register_principal
from sbam_api.tenancy.principal_sessions import PrincipalBinding, PrincipalPurpose
from sbam_api.tenancy.tenant_policy_repository import (
    TenantPolicyTarget,
    install_fixed_tenant_policy,
)
from sqlalchemy import Connection

SCHEMA = "sbam"
_PURPOSE_CODE = {
    PrincipalPurpose.READ: "r",
    PrincipalPurpose.COMMAND: "c",
    PrincipalPurpose.JOB: "j",
    PrincipalPurpose.PRIVATE: "p",
}


def login_name(tenant_id: uuid.UUID, purpose: PrincipalPurpose, generation: int) -> str:
    return f"bt_{tenant_id.hex}_{_PURPOSE_CODE[purpose]}{generation}"


def install_barriers(connection: Connection) -> list[str]:
    """Install the fixed tenant barrier on all catalogue tables not yet protected; returns names."""
    done = []
    for schema, table, column in barrier_targets():
        existing = connection.exec_driver_sql(
            "SELECT 1 FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid "
            "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s AND c.relname=%s "
            "AND p.polname='bam_fixed_scope'",
            (schema, table),
        ).first()
        if existing:
            continue
        legacy_permissive = connection.exec_driver_sql(
            "SELECT 1 FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid "
            "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s AND c.relname=%s "
            "AND p.polpermissive",
            (schema, table),
        ).first()
        install_fixed_tenant_policy(
            connection,
            TenantPolicyTarget(schema, table, column),
            positive_entry=legacy_permissive is None,
        )
        done.append(table)
    return done


def grant_exposure(connection: Connection, binding: PrincipalBinding) -> int:
    """GRANT the reviewed per-table privileges of the binding's purpose to its LOGIN only."""
    connection.exec_driver_sql(
        sql.SQL("GRANT USAGE ON SCHEMA {} TO {}")
        .format(sql.Identifier(SCHEMA), sql.Identifier(binding.login))
        .as_string()
    )
    count = 0
    for name, exposure in sorted(all_exposures().items()):
        privileges = exposure.for_purpose(binding.purpose)
        if not privileges:
            continue
        connection.exec_driver_sql(
            sql.SQL("GRANT {} ON TABLE {} TO {}")
            .format(
                sql.SQL(", ").join(sql.SQL(p) for p in privileges),
                sql.Identifier(SCHEMA, name),
                sql.Identifier(binding.login),
            )
            .as_string()
        )
        count += 1
    if binding.purpose is PrincipalPurpose.JOB:
        for table, (privilege, columns) in JOB_COLUMNS.items():
            connection.exec_driver_sql(
                sql.SQL("GRANT {} ({}) ON TABLE {} TO {}")
                .format(
                    sql.SQL(privilege),
                    sql.SQL(", ").join(sql.Identifier(c) for c in columns),
                    sql.Identifier(SCHEMA, table),
                    sql.Identifier(binding.login),
                )
                .as_string()
            )
    if binding.purpose is PrincipalPurpose.COMMAND:
        # The ordered authority guard takes the tenant row FOR SHARE, which PostgreSQL gates on a
        # column UPDATE privilege. One harmless audit column only: the row stays unchangeable.
        connection.exec_driver_sql(
            sql.SQL("GRANT UPDATE (updated_at) ON TABLE {} TO {}")
            .format(sql.Identifier(SCHEMA, "tenants"), sql.Identifier(binding.login))
            .as_string()
        )
    return count


def revoke_legacy_runtime(connection: Connection, role: str = "sbam_app") -> None:
    """Activation step: the legacy shared runtime role keeps NO table access (migrations use the
    schema owner). Also removes the default privileges that would re-grant future tables."""
    ident = sql.Identifier(role)
    exists = connection.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).first()
    if exists is None:
        return
    for statement in (
        "REVOKE ALL ON ALL TABLES IN SCHEMA sbam FROM {}",
        "REVOKE ALL ON ALL SEQUENCES IN SCHEMA sbam FROM {}",
        "ALTER DEFAULT PRIVILEGES IN SCHEMA sbam REVOKE ALL ON TABLES FROM {}",
        "ALTER DEFAULT PRIVILEGES IN SCHEMA sbam REVOKE ALL ON SEQUENCES FROM {}",
    ):
        connection.exec_driver_sql(sql.SQL(statement).format(ident).as_string())


def provision_principal(
    connection: Connection,
    *,
    tenant_id: uuid.UUID,
    purpose: PrincipalPurpose,
    generation: int,
    database: str,
    valid_until: datetime,
    operation_id: uuid.UUID,
) -> tuple[PrincipalBinding, str]:
    """Create the LOGIN, register its mapping, grant its exposure. Returns (binding, password)."""
    login = login_name(tenant_id, purpose, generation)
    password = secrets.token_urlsafe(32)
    connection.exec_driver_sql(
        sql.SQL(
            "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
            "NOBYPASSRLS CONNECTION LIMIT 8 PASSWORD {}"
        )
        .format(sql.Identifier(login), sql.Literal(password))
        .as_string()
    )
    oid = connection.exec_driver_sql(
        "SELECT oid FROM pg_roles WHERE rolname=%s", (login,)
    ).scalar_one()
    binding = PrincipalBinding(tenant_id, login, database, generation, purpose)
    register_principal(
        connection, binding, role_oid=oid, valid_until=valid_until, operation_id=operation_id
    )
    grant_exposure(connection, binding)
    return binding, password


def write_local_routing(
    directory: Path,
    bindings: list[tuple[PrincipalBinding, str]],
    *,
    host: str,
    port: int,
    sslmode: str = "verify-full",
    sslrootcert: str | None = None,
    lifecycle_dsn: str | None = None,
) -> Path:
    """Write the trusted routing config + secret files (0600) for the local delivery adapter."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    secrets_dir = directory / "secrets"
    secrets_dir.mkdir(mode=0o700, exist_ok=True)
    for binding, password in bindings:
        file = secrets_dir / binding.login
        file.touch(mode=0o600)
        file.write_text(password)
    config = {
        "host": host,
        "port": port,
        "sslmode": sslmode,
        "sslrootcert": sslrootcert,
        "secrets_dir": str(secrets_dir),
        "bindings": [
            {
                "tenant_id": str(b.tenant_id),
                "login": b.login,
                "database": b.database,
                "generation": b.credential_generation,
                "purpose": b.purpose.value,
            }
            for b, _ in bindings
        ],
    }
    if lifecycle_dsn:
        dsn_file = directory / "lifecycle.dsn"
        dsn_file.touch(mode=0o600)
        dsn_file.write_text(lifecycle_dsn)
        config["lifecycle_dsn_file"] = str(dsn_file)
    path = directory / "routing.json"
    path.touch(mode=0o600)
    path.write_text(json.dumps(config))
    return path


def exposure_summary() -> dict[str, int]:
    """How many relations each purpose can reach (review aid; also asserted in tests)."""
    counts = {p.value: 0 for p in PrincipalPurpose}
    for exposure in all_exposures().values():
        for purpose in PrincipalPurpose:
            if exposure.for_purpose(purpose):
                counts[purpose.value] += 1
    return counts


def install_platform_interface(
    connection: Connection,
    *,
    job_login: str,
    password: str,
    workspace_login: str | None = None,
    workspace_password: str | None = None,
) -> None:
    """Maintenance install of the reviewed platform SQL interface (`db/platform_sql.py`).

    Creates the NOLOGIN routine owner (BYPASSRLS only so its definer routines can see all tenants;
    it holds just the column privileges listed in `platform_sql`), the routines, and ONE dedicated
    platform-job LOGIN (no BYPASSRLS, no table privileges) with EXECUTE on exactly those routines.
    """
    from sbam_api.db.platform_sql import OWNER, execute_grants, platform_ddl

    connection.exec_driver_sql(
        sql.SQL("CREATE ROLE {} NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS")
        .format(sql.Identifier(OWNER))
        .as_string()
    )
    connection.exec_driver_sql(
        sql.SQL(
            "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
            "NOBYPASSRLS CONNECTION LIMIT 4 PASSWORD {}"
        )
        .format(sql.Identifier(job_login), sql.Literal(password))
        .as_string()
    )
    for statement in platform_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    for statement in execute_grants(job_login):
        connection.exec_driver_sql(statement)
    if workspace_login is not None:
        from sbam_api.db.platform_sql import WORKSPACE_SIGNATURES

        if workspace_password is None or workspace_login == job_login:
            raise ValueError("a distinct workspace login and password are required")
        connection.exec_driver_sql(
            sql.SQL(
                "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
                "NOBYPASSRLS CONNECTION LIMIT 8 PASSWORD {}"
            )
            .format(sql.Identifier(workspace_login), sql.Literal(workspace_password))
            .as_string()
        )
        for statement in execute_grants(workspace_login, WORKSPACE_SIGNATURES):
            connection.exec_driver_sql(statement)
