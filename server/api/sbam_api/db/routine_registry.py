"""Reviewed-routine registry: every authority routine in `bam_auth` / `bam_platform` and the digest
of
its reviewed body, derived from the SAME SQL the installers run. Drift is checked in BOTH
directions against an installed database: a reviewed routine that is missing or whose installed
body differs, and an installed `*_v1` routine in those schemas that is not in the reviewed source
(planted or stale). Owner/maintenance side (activation proof); the per-request boundary keeps its
cheap lease-only check."""

import hashlib
import re
from dataclasses import dataclass

from sbam_api.db import (
    auth_capture_sql,
    auth_command_sql,
    auth_identity_sql,
    auth_job_sql,
    auth_lease_sql,
    auth_mirror_sql,
    auth_principal_sql,
    auth_provisioning_sql,
    auth_registration_sql,
    auth_revocation_sql,
    auth_write_sql,
    platform_accept_sql,
    platform_account_sql,
    platform_admin_sql,
    platform_approval_housekeeping_sql,
    platform_authority_sql,
    platform_email_policy_sql,
    platform_housekeeping_sql,
    platform_membership_sql,
    platform_sql,
)

_FUNCTION = re.compile(
    r"CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(bam_(?:auth|platform))\.(\w+)\s*\(.*?AS\s+\$\$(.*?)\$\$\s*;",
    re.S | re.I,
)
# `auth_admission_sql` is deliberately NOT a source: it is the disabled read-admission variant (no
# installer, no grants) and overloads the name `admit_session_v1` with a different signature than
# the installed routine.
_SOURCES = (
    auth_write_sql.ROUTINES_SQL,
    auth_capture_sql.CAPTURE_SQL,
    auth_command_sql.CREDENTIAL_SQL,
    auth_command_sql.PRIVATE_CREDENTIAL_SQL,
    auth_identity_sql.IDENTITY_SQL,
    auth_job_sql.JOB_CREDENTIAL_SQL,
    auth_job_sql.ROUTINES_SQL,
    auth_lease_sql.LEASE_SQL,
    auth_mirror_sql.MIRROR_SQL,
    auth_principal_sql.PRINCIPAL_SQL,
    auth_provisioning_sql.ROUTINES_SQL,
    auth_registration_sql.REGISTRATION_SQL,
    auth_revocation_sql.REVOCATION_SQL,
    platform_accept_sql.ROUTINES_SQL,
    platform_account_sql.ROUTINES_SQL,
    platform_admin_sql.ROUTINES_SQL,
    platform_approval_housekeeping_sql.ROUTINES_SQL,
    platform_authority_sql.ROUTINES_SQL,
    platform_email_policy_sql.ROUTINES_SQL,
    platform_housekeeping_sql.ROUTINES_SQL,
    platform_membership_sql.ROUTINES_SQL,
    platform_sql.ROUTINES_SQL,
)


def digest(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()


def reviewed_routines() -> dict[tuple[str, str], str]:
    """(schema, name) -> sha256 of the reviewed body text between the dollar quotes."""
    out: dict[tuple[str, str], str] = {}
    for sql_text in _SOURCES:
        for schema, name, body in _FUNCTION.findall(sql_text):
            out[(schema, name)] = digest(body)
    return out


@dataclass(frozen=True)
class Drift:
    missing: tuple[str, ...]  # reviewed but not installed
    changed: tuple[str, ...]  # installed body differs from the reviewed source
    unexpected: tuple[str, ...]  # installed in an authority schema but not reviewed

    @property
    def clean(self) -> bool:
        return not (self.missing or self.changed or self.unexpected)


def drift_from_rows(rows: list[tuple[str, str, str]]) -> Drift:
    reviewed = reviewed_routines()
    installed = {(r[0], r[1]): digest(r[2]) for r in rows}
    changed = tuple(
        sorted(
            f"{s}.{n}"
            for (s, n), d in installed.items()
            if (s, n) in reviewed and reviewed[(s, n)] != d
        )
    )
    unexpected = tuple(sorted(f"{s}.{n}" for (s, n) in installed if (s, n) not in reviewed))
    missing = tuple(sorted(f"{s}.{n}" for (s, n) in reviewed if (s, n) not in installed))
    return Drift(missing=missing, changed=changed, unexpected=unexpected)


DRIFT_QUERY = (
    "SELECT n.nspname, p.proname, p.prosrc FROM pg_proc p "
    "JOIN pg_namespace n ON n.oid=p.pronamespace "
    "WHERE n.nspname IN ('bam_auth','bam_platform')"
)


def routine_drift(connection: object) -> Drift:
    """Compare an installed database with the reviewed source. `missing` is informational for
    optional
    installs (job, operator, accept, housekeeping): the caller decides which families it installed.
    """
    rows = connection.exec_driver_sql(DRIFT_QUERY).all()  # type: ignore[attr-defined]
    return drift_from_rows([(r[0], r[1], r[2]) for r in rows])
