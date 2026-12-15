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
import logging
import secrets
import uuid
from datetime import datetime
from pathlib import Path

from psycopg import sql
from sbam_api.tenancy.exposure_specs import all_exposures
from sbam_api.tenancy.policy_catalog import barrier_targets
from sbam_api.tenancy.principal_registry import register_principal
from sbam_api.tenancy.principal_sessions import PrincipalBinding, PrincipalPurpose
from sbam_api.tenancy.runtime_groups import (
    _grant_authority_entry_points,
    enroll_login,
    exposure_count,
    runtime_group,
)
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
    """Give the LOGIN its purpose's privileges: ONE membership in the shared group, no per-table
    grant (see `runtime_groups`). Returns how many relations the purpose reaches."""
    enroll_login(connection, binding, tables=True)
    return exposure_count(binding.purpose)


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


def install_central_authority(connection: Connection) -> None:
    """Maintenance install of the central authority SQL core (`db/auth_write_sql.py`).

    Run after `install_registry` and `install_barriers`, by the schema owner. Creates the NOLOGIN
    routine owner (no attributes, no membership, no BYPASSRLS: tenant tables stay confined to the
    caller's own tenant by the barrier) and the functions, then grants EXECUTE to the
    request-serving runtime groups that already exist; later groups receive it when set up."""
    from sbam_api.db.auth_write_sql import OWNER, authority_ddl

    connection.exec_driver_sql(
        sql.SQL("CREATE ROLE {} NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS")
        .format(sql.Identifier(OWNER))
        .as_string()
    )
    for statement in authority_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    for purpose in (PrincipalPurpose.READ, PrincipalPurpose.COMMAND):
        group = runtime_group(purpose)
        if connection.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname=%s", (group,)).first():
            _grant_authority_entry_points(connection, sql.Identifier(group))


def install_finance_authority(connection: Connection) -> None:
    """Maintenance install of `bam_finance.reserve_v1` / `transition_v1`
    (`db/../financial_reservations/reserve_security_sql.py`) — RED candidate, NOT reviewed, NOT
    called anywhere yet. Run on top of the already-installed `bam_finance` schema (migration 0096
    created it, owned by the migration role; this does not alter that ownership or any object 0096
    installed). Creates the NOLOGIN routine owner and the two functions, with their exact
    column-level grants. Deliberately installs ZERO EXECUTE grantees: wiring a production caller
    (a runtime/job group) is a separate, explicitly held gate per the posted
    `finance-authority-contract.md` HOLD POLICY, and is not done by this function."""
    from sbam_api.financial_reservations.reserve_security_sql import OWNER, reserve_ddl

    connection.exec_driver_sql(
        sql.SQL("CREATE ROLE {} NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS")
        .format(sql.Identifier(OWNER))
        .as_string()
    )
    for statement in reserve_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})


def install_finance_terminal_settlement(connection: Connection) -> None:
    """Maintenance install of `bam_finance.settle_v1`
    (`financial_reservations/settle_security_sql.py`) — RED candidate, NOT reviewed, NOT called
    anywhere yet. Run ON TOP OF `install_finance_authority` (`bam_finance_owner` must already
    exist) and of migration 0096's already-applied terminal-settlement tables/functions/triggers.
    Grants `bam_finance_owner` only what `settle_v1` and the 0096 functions it calls
    (`apply_terminal_v1`, transitively `validate_resolution_v1`) actually touch. Deliberately
    installs ZERO EXECUTE grantees for `settle_v1` itself: wiring a production caller is the same
    separately held gate `install_finance_authority` already documents."""
    from sbam_api.financial_reservations.settle_security_sql import settle_ddl

    for statement in settle_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})


def install_credential_c0(connection: Connection) -> None:
    """Maintenance install of the C0 credential check (`bam_auth.assert_credential_v1`) ON TOP of an
    already-installed central authority (`install_central_authority` created the schema/owner). The
    pooled-root C0 receipt (`tenancy/credential_receipt.py`) runs this ONCE to prove the current
    restricted LOGIN/OID/tenant/generation/purpose mapping under the registry SHARE guard before the
    adapter adopts the session. EXECUTE is granted to the COMMAND runtime group ONLY (the reviewed
    allowlist): the function itself refuses any binding whose purpose is not 'command'."""
    from sbam_api.db.auth_command_sql import CREDENTIAL_SIGNATURE, credential_ddl

    for statement in credential_ddl()[1:]:  # skip CREATE SCHEMA bam_auth (already installed)
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    group = runtime_group(PrincipalPurpose.COMMAND)
    if connection.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname=%s", (group,)).first():
        connection.exec_driver_sql(
            sql.SQL("GRANT USAGE ON SCHEMA bam_auth TO {}")
            .format(sql.Identifier(group))
            .as_string()
        )
        connection.exec_driver_sql(
            sql.SQL("GRANT EXECUTE ON FUNCTION " + CREDENTIAL_SIGNATURE + " TO {}")
            .format(sql.Identifier(group))
            .as_string()
        )


def install_admission_capture(connection: Connection) -> None:
    """Maintenance install of the CURRENT-admission capture READ routine
    (`bam_auth.admission_capture_v1`, `db/auth_capture_sql.py`) on top of an installed central
    authority. EXECUTE to the COMMAND runtime group only; it takes R0/R1 FOR SHARE to COMMIT so the
    joined command never needs a raw privilege on the global issuer/principal/family tables."""
    from sbam_api.db.auth_capture_sql import CAPTURE_SIGNATURE, capture_ddl

    for statement in capture_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    group = runtime_group(PrincipalPurpose.COMMAND)
    if connection.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname=%s", (group,)).first():
        connection.exec_driver_sql(
            sql.SQL("GRANT USAGE ON SCHEMA bam_auth TO {}")
            .format(sql.Identifier(group))
            .as_string()
        )
        connection.exec_driver_sql(
            sql.SQL("GRANT EXECUTE ON FUNCTION " + CAPTURE_SIGNATURE + " TO {}")
            .format(sql.Identifier(group))
            .as_string()
        )


# Authority tables the joined customer command touches on its OWN tenant root. They are deliberately
# absent from the generic exposure catalogue (zero generic exposure); this narrow reviewed interface
# is the ONLY tenant-principal access: per-tenant RLS (own rows only), SELECT, a harmless column
# absent from the generic exposure catalogue (zero generic exposure); this narrow,
# reviewed interface
# Lease and journal rows change ONLY through `bam_auth.apply_lease_mutation_v1`.
_JOINED_LOCK_COLUMN = {
    "tenant_principal_bindings": "updated_at",
    "customer_security_epochs": "updated_at",
    "customer_session_admissions": "updated_at",
    # row locks (FOR UPDATE/SHARE) need a column UPDATE privilege; changing the lease itself is NOT
    # possible this way because every lease/journal write is the routine below
    "customer_session_leases": "updated_at",
}
_JOINED_TABLES = (
    "tenant_principal_bindings",
    "customer_security_epochs",
    "customer_session_admissions",
    "customer_session_leases",
    "customer_session_operations",
)


def install_joined_command_interface(
    connection: Connection, purpose: PrincipalPurpose = PrincipalPurpose.COMMAND
) -> None:
    """Maintenance install of the narrow tenant interface to the authority tables the joined
    command needs (see the block comment above), for ONE joined-command purpose: COMMAND, or
    PRIVATE (the private actor stores run the same joined transaction, so a revocation is atomic
    with a private write). Requires the central authority + that purpose's runtime group. The
    reviewed lease routine is created once (with COMMAND) and EXECUTE-granted per purpose."""
    if purpose not in JOINED_PURPOSES:
        raise ValueError("only COMMAND and PRIVATE run the joined command")
    group = runtime_group(purpose)
    grp = sql.Identifier(group)
    all_groups = [runtime_group(p) for p in PrincipalPurpose]
    scope = (
        "bam_joined_command_scope"
        if purpose is PrincipalPurpose.COMMAND
        else ("bam_joined_" + purpose.value + "_scope")
    )
    for table in _JOINED_TABLES:
        tbl = sql.Identifier("sbam", table)
        other_roles = [
            r[0]
            for r in connection.exec_driver_sql(
                "SELECT DISTINCT r.rolname FROM pg_class c, aclexplode(c.relacl) a "
                "JOIN pg_roles r ON r.oid=a.grantee WHERE c.oid=%s::regclass "
                "AND NOT (r.rolname = ANY(%s)) AND r.oid<>c.relowner",
                (f"sbam.{table}", all_groups),
            )
        ]
        connection.exec_driver_sql(
            sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(tbl).as_string()
        )
        for role in other_roles:  # preserve the access every existing authority routine owner has
            policy = sql.Identifier("bam_joined_keep_" + role[:40])
            connection.exec_driver_sql(
                sql.SQL("DROP POLICY IF EXISTS {} ON {}").format(policy, tbl).as_string()
            )
            connection.exec_driver_sql(
                sql.SQL("CREATE POLICY {} ON {} FOR ALL TO {} USING (true) WITH CHECK (true)")
                .format(policy, tbl, sql.Identifier(role))
                .as_string()
            )
        connection.exec_driver_sql(
            sql.SQL("DROP POLICY IF EXISTS {} ON {}").format(sql.Identifier(scope), tbl).as_string()
        )
        connection.exec_driver_sql(
            sql.SQL(
                "CREATE POLICY {} ON {} FOR ALL TO {} "
                "USING (tenant_id=(SELECT b.tenant_id FROM bam_guard.tenant_binding() b)) "
                "WITH CHECK (tenant_id=(SELECT b.tenant_id FROM bam_guard.tenant_binding() b))"
            )
            .format(sql.Identifier(scope), tbl, grp)
            .as_string()
        )
        connection.exec_driver_sql(sql.SQL("GRANT SELECT ON {} TO {}").format(tbl, grp).as_string())
        if table in _JOINED_LOCK_COLUMN:
            connection.exec_driver_sql(
                sql.SQL("GRANT UPDATE ({}) ON {} TO {}")
                .format(sql.Identifier(_JOINED_LOCK_COLUMN[table]), tbl, grp)
                .as_string()
            )
    from sbam_api.db.auth_lease_sql import LEASE_SIGNATURE, lease_ddl

    if purpose is PrincipalPurpose.COMMAND:  # the routine itself is created exactly once
        for statement in lease_ddl():
            connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    connection.exec_driver_sql(
        sql.SQL("GRANT EXECUTE ON FUNCTION " + LEASE_SIGNATURE + " TO {}").format(grp).as_string()
    )
    # NO direct DML: the lease and the journal change only through the reviewed routine above.
    if purpose is PrincipalPurpose.COMMAND:
        install_mirror_login(connection)  # the first-request users-mirror routine (item B)
        # The JOB authority routines are part of the same install (migration 0106 supplies their
        # tables): created once here, EXECUTE-granted to the JOB/COMMAND groups that already exist;
        # a group created later is granted by `grant_job_authority` and proven by
        # `activate_routing`.
        install_job_authority(connection)


JOINED_PURPOSES = (PrincipalPurpose.COMMAND, PrincipalPurpose.PRIVATE)


def install_mirror_login(connection: Connection) -> None:
    """Maintenance install of `bam_auth.mirror_login_v1` (db/auth_mirror_sql.py): the owner's column
    privileges, the routine, and EXECUTE to the tenant COMMAND runtime group ONLY (not
    READ/PRIVATE/JOB). Requires the central authority (`bam_auth_owner`, `caller_tenant_v1`)."""
    from sbam_api.db.auth_mirror_sql import execute_grants, mirror_ddl

    _install_auth_email_policy(
        connection
    )  # mirror_login_v1 calls its eligibility routine at activation
    for statement in mirror_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    group = runtime_group(PrincipalPurpose.COMMAND)
    if connection.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname=%s", (group,)).first():
        for statement in execute_grants(sql.Identifier(group).as_string()):
            connection.exec_driver_sql(statement, execution_options={"no_parameters": True})


def upgrade_lease_routine(connection: Connection) -> None:
    """Maintenance (owner connection): bring an installed `apply_lease_mutation_v1` to the
    reviewed body. CREATE OR REPLACE preserves owner, SECURITY DEFINER ACL and grants; refuses
    unless already installed."""
    from sbam_api.db.auth_lease_sql import LEASE_REPLACE_SQL, LEASE_SIGNATURE, lease_body_current

    if (
        connection.exec_driver_sql("SELECT to_regprocedure(%s)", (LEASE_SIGNATURE,)).scalar()
        is None
    ):
        raise ValueError("the lease routine is not installed; run install_joined_command_interface")
    connection.exec_driver_sql(LEASE_REPLACE_SQL, execution_options={"no_parameters": True})
    if not lease_body_current(connection):
        raise ValueError("lease routine body does not match the reviewed source after upgrade")


def install_private_authority(connection: Connection) -> None:
    """Maintenance install of the PRIVATE purpose's narrow authority interface, ON TOP of an
    installed central authority, COMMAND C0, admission capture and COMMAND joined interface:

    * `bam_auth.assert_private_credential_v1` (the C0 proof bound to 'private'), and
    * EXECUTE for the PRIVATE runtime group on EXACTLY three routines: that credential routine,
      `admission_capture_v1` and `apply_lease_mutation_v1`, plus the same own-tenant authority
      table interface COMMAND has (`install_joined_command_interface(PRIVATE)`).

    The PRIVATE group gets NO other `bam_auth` routine (no admit/revoke/hold/operator). READ and JOB
    still get none. Why: private writes (assistant threads, connections) must be atomic with the
    caller's current session authority; a non-atomic fence would let a write commit after a
    concurrent logout-all."""
    from sbam_api.db.auth_capture_sql import CAPTURE_SIGNATURE
    from sbam_api.db.auth_command_sql import PRIVATE_CREDENTIAL_SIGNATURE, private_credential_ddl

    group = runtime_group(PrincipalPurpose.PRIVATE)
    if not connection.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname=%s", (group,)).first():
        raise ValueError("the PRIVATE runtime group must exist first")
    for statement in private_credential_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    grp = sql.Identifier(group)
    connection.exec_driver_sql(
        sql.SQL("GRANT USAGE ON SCHEMA bam_auth TO {}").format(grp).as_string()
    )
    for signature in (PRIVATE_CREDENTIAL_SIGNATURE, CAPTURE_SIGNATURE):
        connection.exec_driver_sql(
            sql.SQL("GRANT EXECUTE ON FUNCTION " + signature + " TO {}").format(grp).as_string()
        )
    install_joined_command_interface(connection, PrincipalPurpose.PRIVATE)
    # A private-actor handler re-verifies the caller's project assignment FOR SHARE in its own
    # transaction (the tenant, user, project and membership rows). PostgreSQL gates a row lock on a
    # column UPDATE privilege, so the group gets the ONE harmless audit column on those tables, as
    # COMMAND has it on `tenants`; the rows stay otherwise unchangeable.
    for table in ("tenants", "users", "projects", "project_members"):
        connection.exec_driver_sql(
            sql.SQL("GRANT UPDATE (updated_at) ON TABLE {} TO {}")
            .format(sql.Identifier(SCHEMA, table), grp)
            .as_string()
        )


def install_job_authority(connection: Connection) -> None:
    """Maintenance install of the JOB authority routines (`db/auth_job_sql.py`, docs/security/
    job-authority.md) ON TOP of an installed central authority and migration 0106 (the grant and
    journal tables). EXECUTE goes to exactly two runtime groups, each only the routines it needs:

    * JOB: the C0 proof bound to 'job', `job_run_capture_v1`, `apply_job_operation_v1`,
      `renew_job_run_v1` (a durable activity runs ONE joined JOB command on the run grant);
    * COMMAND: `create_job_run_grant_v1`, `revoke_job_run_v1`, `revoke_project_job_runs_v1` (the
      human start / cancel paths write the grant; no tenant principal has DML on grant or journal).

    READ and PRIVATE get none; JOB gets no COMMAND/PRIVATE/admit/revoke/hold/operator routine and no
    authority-table privilege."""
    from sbam_api.db.auth_job_sql import job_ddl

    for statement in job_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    # The 0068 default privileges give the legacy runtime role DML on every new table, including
    # these two; "no principal has DML on them" must hold from install, not only after
    # `revoke_legacy_runtime`.
    if connection.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname='sbam_app'").first():
        connection.exec_driver_sql(
            "REVOKE ALL ON sbam.job_run_grants, sbam.job_operations, "
            "sbam.job_run_lineage, sbam.job_spawn_policy, sbam.job_system_scopes FROM sbam_app"
        )
    for purpose in (PrincipalPurpose.JOB, PrincipalPurpose.COMMAND):
        group = runtime_group(purpose)
        if not connection.exec_driver_sql(
            "SELECT 1 FROM pg_roles WHERE rolname=%s", (group,)
        ).first():
            # NOT silent: a group created later must be granted by `grant_job_authority`, and a
            # provisioning order that forgets it leaves this purpose without EXECUTE (fail-closed
            # but broken)
            logging.getLogger(__name__).warning(
                "install_job_authority: runtime group %s does not exist yet; run "
                "grant_job_authority(%s) after creating it",
                group,
                purpose.name,
            )
            continue
        grant_job_authority(connection, purpose)


def grant_job_authority(connection: Connection, purpose: PrincipalPurpose) -> None:
    """EXECUTE on the JOB-authority routines for ONE runtime group (JOB or COMMAND only)."""
    from sbam_api.db.auth_job_sql import COMMAND_SIGNATURES, JOB_SIGNATURES

    signatures: tuple[str, ...]
    if purpose is PrincipalPurpose.JOB:
        signatures = JOB_SIGNATURES
    elif purpose is PrincipalPurpose.COMMAND:
        signatures = COMMAND_SIGNATURES
    else:
        raise ValueError("only JOB and COMMAND receive JOB-authority routines")
    grp = sql.Identifier(runtime_group(purpose))
    connection.exec_driver_sql(
        sql.SQL("GRANT USAGE ON SCHEMA bam_auth TO {}").format(grp).as_string()
    )
    for signature in signatures:
        connection.exec_driver_sql(
            sql.SQL("GRANT EXECUTE ON FUNCTION " + signature + " TO {}").format(grp).as_string()
        )


def install_operator_authority(
    connection: Connection,
    *,
    operator_login: str,
    password: str,
    session_login: str | None = None,
    session_password: str | None = None,
) -> None:
    """Maintenance install of the operator authority (`db/platform_authority_sql.py`), after
    `install_platform_interface`. `operator_login` may run every operator routine (the operations
    host tool). `session_login` (optional, separate) may only admit/revoke operator SESSIONS, which
    is what the API needs; it can neither grant nor reset anything."""
    from sbam_api.db.platform_authority_sql import (
        ADMIT_ONLY,
        operator_ddl,
        operator_grants,
    )

    for login, pw in ((operator_login, password), (session_login, session_password)):
        if login is None:
            continue
        if pw is None:
            raise ValueError("a password is required for each operator login")
        connection.exec_driver_sql(
            sql.SQL(
                "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
                "NOBYPASSRLS CONNECTION LIMIT 4 PASSWORD {}"
            )
            .format(sql.Identifier(login), sql.Literal(pw))
            .as_string()
        )
    for statement in operator_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    for statement in operator_grants(operator_login):
        connection.exec_driver_sql(statement)
    if session_login is not None:
        for statement in operator_grants(session_login, ADMIT_ONLY):
            connection.exec_driver_sql(statement)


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
    from sbam_api.db.platform_sql import OWNER, SIGNATURES, execute_grants, platform_ddl

    existing = connection.exec_driver_sql(
        "SELECT rolbypassrls, rolsuper, rolcanlogin, rolcreaterole, rolcreatedb "
        "FROM pg_roles WHERE rolname=%s",
        (OWNER,),
    ).first()
    if existing is None:
        connection.exec_driver_sql(
            sql.SQL(
                "CREATE ROLE {} NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS"
            )
            .format(sql.Identifier(OWNER))
            .as_string()
        )
    elif tuple(existing) != (True, False, False, False, False):
        # Pre-created by the cluster superuser (the installing login cannot hold BYPASSRLS itself):
        # accepted only with exactly the reviewed attributes; anything else is refused, never
        # adjusted.
        raise RuntimeError(f"role {OWNER} exists with unexpected attributes")
    connection.exec_driver_sql(
        sql.SQL(
            "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
            "NOBYPASSRLS CONNECTION LIMIT 4 PASSWORD {}"
        )
        .format(sql.Identifier(job_login), sql.Literal(password))
        .as_string()
    )
    from sbam_api.db.platform_housekeeping_sql import HOUSEKEEPING_SIGNATURES, housekeeping_ddl
    from sbam_api.db.platform_reconciler_sql import RECONCILER_SIGNATURES, reconciler_ddl

    for statement in (*platform_ddl(), *housekeeping_ddl(), *reconciler_ddl()):
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    for statement in execute_grants(
        job_login, (*SIGNATURES, *HOUSEKEEPING_SIGNATURES, *RECONCILER_SIGNATURES)
    ):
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


def install_account_authority(connection: Connection, *, login: str) -> None:
    """Maintenance install of the ACCOUNT session authority (`db/platform_account_sql.py`, migration
    0107's `account_sessions`), after `install_platform_interface` and `install_operator_authority`
    (the platform owner role and the identity tables exist). EXECUTE goes to ONE existing LOGIN:
    the workspace-resolution LOGIN the API already uses for a no-tenant account. Never a tenant
    principal, never the legacy runtime role.
    """
    from sbam_api.db.platform_account_sql import account_ddl, account_grants

    for statement in account_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    for statement in account_grants(login):
        connection.exec_driver_sql(statement)


def install_platform_admin_authority(connection: Connection, *, login: str) -> None:
    """Maintenance install of the platform ADMIN-WRITE authority (`db/platform_admin_sql.py`,
    migration 0108's `platform_operations`), after `install_platform_interface` and
    `install_operator_authority`. EXECUTE on the admin-write routines goes to ONE existing LOGIN:
    the operator-SESSION login the API already uses for operator admission. The internal
    `operator_authorize_v1` is executable by nobody else. Never a tenant principal, never the
    legacy runtime role."""
    from sbam_api.db.platform_admin_sql import admin_ddl, admin_grants

    for statement in admin_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    for statement in admin_grants(login):
        connection.exec_driver_sql(statement)


def _install_platform_eligibility(connection: Connection) -> None:
    """The `bam_platform` copy of the tenant email-policy eligibility routine (idempotent)."""
    from sbam_api.db.platform_email_policy_sql import platform_eligibility_ddl

    for statement in platform_eligibility_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})


def _install_auth_email_policy(connection: Connection) -> None:
    """The `bam_auth` family of the tenant email policy (eligibility copy, tenant check, update
    routine) and EXECUTE on the check and update routines to the tenant COMMAND runtime group ONLY.
    """
    from sbam_api.db.platform_email_policy_sql import email_policy_ddl, execute_grants

    for statement in email_policy_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    group = runtime_group(PrincipalPurpose.COMMAND)
    if connection.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname=%s", (group,)).first():
        for statement in execute_grants(sql.Identifier(group).as_string()):
            connection.exec_driver_sql(statement, execution_options={"no_parameters": True})


def install_email_policy_authority(connection: Connection) -> None:
    """Maintenance (owner connection), for a database whose accept/mirror routines are ALREADY
    installed: installs the tenant email-policy routines (needs migration 0120 and the central
    authority) and brings the installed activation routines to their reviewed re-check bodies with
    CREATE OR REPLACE (owner, ACL and grants preserved), including the five provisioning/approval
    authority routines (re-running `install_provisioning_mirror` is NOT a maintenance path: it is a
    plain CREATE). A routine that is not installed is left alone (its own installer installs the
    reviewed body); the platform copy is installed only where the platform owner role exists."""
    from sbam_api.db import platform_accept_sql, platform_membership_sql
    from sbam_api.db.platform_email_policy_sql import replace_sql

    _install_auth_email_policy(connection)

    def present(signature: str) -> bool:
        return (
            connection.exec_driver_sql("SELECT to_regprocedure(%s)", (signature,)).scalar()
            is not None
        )

    from sbam_api.db.auth_mirror_sql import MIRROR_SQL

    if present("bam_auth.mirror_login_v1(text,text,text,text,boolean)"):
        connection.exec_driver_sql(
            replace_sql(MIRROR_SQL), execution_options={"no_parameters": True}
        )
    from sbam_api.db import auth_provisioning_sql

    if present(
        auth_provisioning_sql.MIRROR_SIGNATURE
    ):  # all five provisioning routines are installed together
        connection.exec_driver_sql(
            replace_sql(auth_provisioning_sql.ROUTINES_SQL),
            execution_options={"no_parameters": True},
        )
    if connection.exec_driver_sql(
        "SELECT 1 FROM pg_roles WHERE rolname='bam_platform_owner'"
    ).first():
        _install_platform_eligibility(connection)
        if present(platform_accept_sql.ACCEPT_SIGNATURE):
            connection.exec_driver_sql(
                replace_sql(platform_accept_sql.ROUTINES_SQL),
                execution_options={"no_parameters": True},
            )
        if present(platform_membership_sql.MEMBERSHIP_SIGNATURE):
            connection.exec_driver_sql(
                replace_sql(platform_membership_sql.ROUTINES_SQL),
                execution_options={"no_parameters": True},
            )


def install_invitation_accept(connection: Connection, *, login: str, password: str) -> None:
    """Maintenance install, ON TOP of `install_platform_interface` (the platform owner role exists):
    the anonymous invitation-accept routine and ONE dedicated LOGIN with EXECUTE on it alone."""
    from sbam_api.db.platform_accept_sql import ACCEPT_SIGNATURES, accept_ddl
    from sbam_api.db.platform_sql import execute_grants

    if not password:
        raise ValueError("a password is required")
    connection.exec_driver_sql(
        sql.SQL(
            "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
            "NOBYPASSRLS CONNECTION LIMIT 4 PASSWORD {}"
        )
        .format(sql.Identifier(login), sql.Literal(password))
        .as_string()
    )
    _install_platform_eligibility(
        connection
    )  # accept_invitation_v1 re-checks the tenant email policy
    for statement in accept_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    for statement in execute_grants(sql.Identifier(login).as_string(), ACCEPT_SIGNATURES):
        connection.exec_driver_sql(statement)


def install_membership_accept(connection: Connection, *, login: str) -> None:
    """Maintenance install of the membership-invitation accept routine
    (`db/platform_membership_sql.py`), after `install_platform_interface`,
    `install_operator_authority` and `install_account_authority` (the owner role and the
    identity/account tables exist). EXECUTE on `accept_membership_v1` goes to ONE existing LOGIN:
    the workspace/account LOGIN the API already uses for a no-tenant account. The internal
    `account_authorize_v1` is executable by nobody else. Never a tenant principal, never the
    legacy runtime role."""
    from sbam_api.db.platform_membership_sql import membership_ddl, membership_grants

    _install_platform_eligibility(
        connection
    )  # accept_membership_v1 re-checks the tenant email policy
    for statement in membership_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    for statement in membership_grants(login):
        connection.exec_driver_sql(statement)


def install_provisioning_mirror(connection: Connection) -> None:
    """Maintenance install of `bam_auth.apply_provisioning_mirror_v1`
    (`db/auth_provisioning_sql.py`)
    ON TOP of an installed central authority (it calls `caller_tenant_v1`) and migration 0106's
    operation table. EXECUTE goes to the JOB runtime group ONLY (no COMMAND, READ or PRIVATE group,
    no tenant principal directly); the JOB principals get no DML on `users` for this purpose, the
    routine is their only way to change the mirror.
    """
    from sbam_api.db.auth_provisioning_sql import provisioning_ddl, provisioning_grants

    # the source/approval authority checks call `bam_auth.email_policy_eligible_v1`: it must exist
    # first
    _install_auth_email_policy(connection)
    for statement in provisioning_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    group = runtime_group(PrincipalPurpose.JOB)
    if connection.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname=%s", (group,)).first():
        for statement in provisioning_grants(sql.Identifier(group).as_string()):
            connection.exec_driver_sql(statement)
    else:  # NOT silent: a group created later is granted by `grant_provisioning_mirror`
        logging.getLogger(__name__).warning(
            "install_provisioning_mirror: runtime group %s does not exist yet", group
        )


def grant_provisioning_mirror(connection: Connection) -> None:
    """EXECUTE on the mirror routine for the JOB runtime group (after the group is created)."""
    from sbam_api.db.auth_provisioning_sql import provisioning_grants

    group = sql.Identifier(runtime_group(PrincipalPurpose.JOB)).as_string()
    for statement in provisioning_grants(group):
        connection.exec_driver_sql(statement)


def install_approval_housekeeping(connection: Connection, *, login: str) -> None:
    """Maintenance install of `bam_platform.purge_account_approvals_v1`
    (`db/platform_approval_housekeeping_sql.py`), after `install_platform_interface`. EXECUTE goes
    to ONE existing LOGIN: the platform-job LOGIN, as for the other housekeeping routines. Never a
    tenant principal, never the legacy runtime role."""
    from sbam_api.db.platform_approval_housekeeping_sql import (
        APPROVAL_HOUSEKEEPING_SIGNATURES,
        approval_housekeeping_ddl,
    )
    from sbam_api.db.platform_sql import execute_grants

    for statement in approval_housekeeping_ddl():
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    for statement in execute_grants(
        sql.Identifier(login).as_string(), APPROVAL_HOUSEKEEPING_SIGNATURES
    ):
        connection.exec_driver_sql(statement)
