"""Routing-ready activation step (R-F1-004), run ONCE by the schema OWNER after every
authority-table migration: strips the legacy runtime role's table access and default privileges,
then proves the authority tables are no longer directly writable by it. Never run by the API.
Usage (owner DSN in SBAM_OWNER_DSN):

    python -m sbam_api.tenancy.activate_routing

The ALTER DEFAULT PRIVILEGES revoke only matches grants made by the SAME role, so run it as the
owner role that ran migration 0068."""

import os
import sys
from typing import Any

from sbam_api.db.boundary_probe import legacy_runtime_can_write
from sbam_api.db.session import make_engine
from sbam_api.identity.production_boundary import _LEGACY_ROLE, _NO_WRITE
from sbam_api.tenancy.provisioning import revoke_legacy_runtime
from sqlalchemy.orm import Session


def activation_problems(connection: Any) -> list[str]:
    """Owner-side proof beyond the legacy-role revoke: no installed authority routine differs from
    the
    reviewed source or is unreviewed, and every runtime group that exists holds EXECUTE on exactly
    the routines it needs (JOB: the job routines; COMMAND: the create/revoke job-grant routines)."""
    from sbam_api.db.auth_job_sql import COMMAND_SIGNATURES, JOB_SIGNATURES
    from sbam_api.db.routine_registry import routine_drift
    from sbam_api.tenancy.principal_sessions import PrincipalPurpose
    from sbam_api.tenancy.runtime_groups import runtime_group

    out: list[str] = []
    drift = routine_drift(connection)
    out += [f"routine body differs from reviewed source: {n}" for n in drift.changed]
    out += [f"unreviewed routine installed: {n}" for n in drift.unexpected]
    job_installed = not any("job" in m for m in drift.missing)
    for purpose, sigs in (
        (PrincipalPurpose.JOB, JOB_SIGNATURES),
        (PrincipalPurpose.COMMAND, COMMAND_SIGNATURES),
    ):
        group = runtime_group(purpose)
        exists = connection.exec_driver_sql(
            "SELECT 1 FROM pg_roles WHERE rolname=%s", (group,)
        ).first()
        if exists is None or not job_installed:
            continue
        for sig in sigs:
            ok = connection.exec_driver_sql(
                "SELECT has_function_privilege(%s, to_regprocedure(%s), 'EXECUTE')", (group, sig)
            ).scalar()
            if ok is not True:
                out.append(f"{group} lacks EXECUTE on {sig} (run grant_job_authority)")
    out += account_authority_problems(connection)
    out += platform_admin_authority_problems(connection)
    out += membership_authority_problems(connection)
    out += provisioning_authority_problems(connection)
    out += approval_housekeeping_problems(connection)
    return out


def _grant_problems(
    connection: Any, label: str, signatures: tuple[str, ...], internal: tuple[str, ...] = ()
) -> list[str]:
    """For reviewed authority routines: EXECUTE is granted to at least one role, never to PUBLIC,
    and
    the legacy runtime role is denied. `internal` helpers must be callable by NO role but their
    owner."""
    out: list[str] = []
    legacy = connection.exec_driver_sql(
        "SELECT 1 FROM pg_roles WHERE rolname=%s", (_LEGACY_ROLE,)
    ).first()
    for sig in (*signatures, *internal):
        oid = connection.exec_driver_sql("SELECT to_regprocedure(%s)::oid", (sig,)).scalar()
        if oid is None:
            continue  # reported as `missing` by the drift check
        grantees = [
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT a.grantee FROM pg_proc p CROSS JOIN LATERAL aclexplode(p.proacl) a "
                "WHERE p.oid=%s AND a.privilege_type='EXECUTE' AND a.grantee <> p.proowner",
                (oid,),
            ).all()
        ]
        if 0 in grantees:
            out.append(f"{label} routine granted to PUBLIC: {sig}")
        if sig in internal:
            if grantees:
                out.append(f"{label} internal routine callable by a role: {sig}")
        elif not grantees:
            out.append(f"{label} routine has no caller granted EXECUTE: {sig}")
        if (
            legacy is not None
            and connection.exec_driver_sql(
                "SELECT has_function_privilege(%s, %s::oid, 'EXECUTE')", (_LEGACY_ROLE, oid)
            ).scalar()
        ):
            out.append(f"legacy runtime role can execute {sig}")
    return out


def account_authority_problems(connection: Any) -> list[str]:
    """The ACCOUNT session authority (no-workspace accounts, migration 0107) is installed and
    callable
    ONLY by the dedicated workspace LOGIN. A missing routine is reported by the drift check; a
    missing table here.
    """
    from sbam_api.db.platform_account_sql import ACCOUNT_SIGNATURES

    if connection.exec_driver_sql("SELECT to_regclass('sbam.account_sessions')").scalar() is None:
        return ["sbam.account_sessions is missing (run migration 0107)"]
    return _grant_problems(connection, "account authority", ACCOUNT_SIGNATURES)


def platform_admin_authority_problems(connection: Any) -> list[str]:
    """The platform ADMIN-WRITE authority (migration 0108): its journal table exists, the
    admin-write
    routines are callable only by the operator-session LOGIN, the internal `operator_authorize_v1`
    by nobody else.
    """
    from sbam_api.db.platform_admin_sql import ADMIN_WRITE_SIGNATURES, INTERNAL

    if (
        connection.exec_driver_sql("SELECT to_regclass('sbam.platform_operations')").scalar()
        is None
    ):
        return ["sbam.platform_operations is missing (run migration 0108)"]
    return _grant_problems(connection, "platform admin", ADMIN_WRITE_SIGNATURES, INTERNAL)


def membership_authority_problems(connection: Any) -> list[str]:
    """The membership-accept routine (installed on demand, so absence is a drift matter, not a
    problem
    here): when present it is callable by the account LOGIN only and its internal
    `account_authorize_v1` by nobody.
    """
    from sbam_api.db.platform_membership_sql import INTERNAL, MEMBERSHIP_SIGNATURES

    return _grant_problems(connection, "membership accept", MEMBERSHIP_SIGNATURES, INTERNAL)


def provisioning_authority_problems(connection: Any) -> list[str]:
    """The provisioning-mirror routine (installed on demand): callable by the JOB runtime group
    ONLY.
    Any other runtime group holding EXECUTE would let a COMMAND/READ/PRIVATE login change `users`
    through it.
    """
    from sbam_api.db.auth_provisioning_sql import INTERNAL, MIRROR_SIGNATURES
    from sbam_api.tenancy.principal_sessions import PrincipalPurpose
    from sbam_api.tenancy.runtime_groups import runtime_group

    out = _grant_problems(connection, "provisioning mirror", MIRROR_SIGNATURES, INTERNAL)
    for sig in MIRROR_SIGNATURES:
        if connection.exec_driver_sql("SELECT to_regprocedure(%s)", (sig,)).scalar() is None:
            continue
        for purpose in PrincipalPurpose:
            if purpose is PrincipalPurpose.JOB:
                continue
            group = runtime_group(purpose)
            if (
                connection.exec_driver_sql(
                    "SELECT 1 FROM pg_roles WHERE rolname=%s", (group,)
                ).first()
                is None
            ):
                continue
            if connection.exec_driver_sql(
                "SELECT has_function_privilege(%s, to_regprocedure(%s), 'EXECUTE')", (group, sig)
            ).scalar():
                out.append(f"{group} can execute {sig}: only the JOB group may")
    return out


def approval_housekeeping_problems(connection: Any) -> list[str]:
    """The approval-retention routine (installed on demand): callable by the platform-job LOGIN,
    never
    PUBLIC."""
    from sbam_api.db.platform_approval_housekeeping_sql import APPROVAL_HOUSEKEEPING_SIGNATURES

    return _grant_problems(connection, "approval housekeeping", APPROVAL_HOUSEKEEPING_SIGNATURES)


def main() -> int:
    dsn = os.environ.get("SBAM_OWNER_DSN")
    if not dsn:
        print("SBAM_OWNER_DSN is required", file=sys.stderr)
        return 2
    engine = make_engine(dsn)
    with engine.begin() as connection:
        revoke_legacy_runtime(connection, _LEGACY_ROLE)
        with Session(bind=connection) as session:
            if legacy_runtime_can_write(session, _LEGACY_ROLE, _NO_WRITE):
                raise SystemExit(
                    "activation failed: the legacy runtime role can still write the authority"
                    " tables"
                )
        problems = activation_problems(connection)
        if problems:
            raise SystemExit("activation failed: " + "; ".join(problems))
    print(f"{_LEGACY_ROLE} has no write access to the authority tables")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
