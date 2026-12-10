"""Routing-ready activation step (R-F1-004), run ONCE by the schema OWNER after every
authority-table migration: strips the legacy runtime role's table access and default privileges,
then proves the authority tables are no longer directly writable by it. Never run by the API.
Usage (owner DSN in SBAM_OWNER_DSN):

    python -m sbam_api.tenancy.activate_routing

The ALTER DEFAULT PRIVILEGES revoke only matches grants made by the SAME role, so run it as the
owner role that ran migration 0068."""

import os
import sys

from sbam_api.db.boundary_probe import legacy_runtime_can_write
from sbam_api.db.session import make_engine
from sbam_api.identity.production_boundary import _LEGACY_ROLE, _NO_WRITE
from sbam_api.tenancy.provisioning import revoke_legacy_runtime
from sqlalchemy.orm import Session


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
        connection.exec_driver_sql("SELECT 1")
    print(f"{_LEGACY_ROLE} has no write access to the authority tables")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
