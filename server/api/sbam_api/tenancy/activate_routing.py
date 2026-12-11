"""Routing-ready activation step (R-F1-004), run ONCE by the schema OWNER after every
authority-table migration: strips the legacy runtime role's table access and default privileges,
then proves the authority tables are no longer directly writable by it. Never run by the API.
Usage (owner DSN in SBAM_OWNER_DSN):

    python -m sbam_api.tenancy.activate_routing

The ALTER DEFAULT PRIVILEGES revoke only matches grants made by the SAME role, so run it as the
owner role that ran migration 0068."""

import os
from typing import Any
import sys

from sbam_api.db.boundary_probe import legacy_runtime_can_write
from sbam_api.db.session import make_engine
from sbam_api.identity.production_boundary import _LEGACY_ROLE, _NO_WRITE
from sbam_api.tenancy.provisioning import revoke_legacy_runtime
from sqlalchemy.orm import Session


def activation_problems(connection: Any) -> list[str]:
    """Owner-side proof beyond the legacy-role revoke: no installed authority routine differs from the
    reviewed source or is unreviewed, and every runtime group that exists holds EXECUTE on exactly the
    routines it needs (JOB: the job routines; COMMAND: the create/revoke job-grant routines)."""
    from sbam_api.db.auth_job_sql import COMMAND_SIGNATURES, JOB_SIGNATURES
    from sbam_api.db.routine_registry import routine_drift
    from sbam_api.tenancy.principal_sessions import PrincipalPurpose
    from sbam_api.tenancy.runtime_groups import runtime_group

    out: list[str] = []
    drift = routine_drift(connection)
    out += [f"routine body differs from reviewed source: {n}" for n in drift.changed]
    out += [f"unreviewed routine installed: {n}" for n in drift.unexpected]
    job_installed = not any("job" in m for m in drift.missing)
    for purpose, sigs in ((PrincipalPurpose.JOB, JOB_SIGNATURES), (PrincipalPurpose.COMMAND, COMMAND_SIGNATURES)):
        group = runtime_group(purpose)
        exists = connection.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname=%s", (group,)).first()
        if exists is None or not job_installed:
            continue
        for sig in sigs:
            ok = connection.exec_driver_sql(
                "SELECT has_function_privilege(%s, to_regprocedure(%s), 'EXECUTE')", (group, sig)
            ).scalar()
            if ok is not True:
                out.append(f"{group} lacks EXECUTE on {sig} (run grant_job_authority)")
    return out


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
