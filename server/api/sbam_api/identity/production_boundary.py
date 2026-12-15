# ruff: noqa: E501
"""Production execution boundary and externally leased recovery fence for the joined command.

Both are FAIL-CLOSED: anything unexpected raises `CustomerAdapterUnavailableError`.

`DatabaseExecutionBoundary` proves, per pooled root and against the LIVE database, that the session
really is the restricted tenant COMMAND principal the design assumes before any authority SQL runs:
exact C0 receipt for this tenant, COMMAND purpose, not superuser / BYPASSRLS / table owner, EXECUTE on the
reviewed routines, and NO direct write privilege on the lease/journal/binding/epoch/admission tables
(only the row-lock prerequisite grant `updated_at`; all lease writes go through `apply_lease_mutation_v1`). A database that has not been through `install_joined_command_interface`
(or that regressed a grant) refuses every command instead of silently running with more power.

`FileLeaseRecoveryFence` reads the recovery lease the deployment controller publishes OUTSIDE SQL
(`{"deployment_id","generation","valid_until"}` JSON, owner-writable only) and returns a permit that is
never valid longer than 30 s nor past the file's own expiry; missing/expired/malformed/loosely-permissioned
files refuse. Failover bumps `generation` there, after fencing/draining old copies.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import weakref
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from sbam_api.db.boundary_probe import probe_command_boundary
from sbam_api.identity.request_adapters import CustomerAdapterUnavailableError
from sbam_api.identity.session_transactions import CustomerContext, RecoveryPermit
from sbam_api.tenancy.credential_receipt import current_receipt
from sbam_api.tenancy.principal_sessions import PrincipalPurpose

_LEGACY_ROLE = (
    "sbam_app"  # 0068 runtime role; activation (`revoke_legacy_runtime`) strips its table access
)

_REFUSED = "customer execution boundary unavailable"
_log = logging.getLogger(__name__)


def _refuse(check: str) -> CustomerAdapterUnavailableError:
    """The public message stays fixed; WHICH check failed goes to the operator log (no secrets)."""
    _log.warning("execution boundary refused: %s", check)
    return CustomerAdapterUnavailableError(_REFUSED)


_NO_WRITE = (
    "customer_session_leases",
    "customer_session_operations",
    "tenant_principal_bindings",
    "customer_security_epochs",
    "customer_session_admissions",
    "job_run_grants",  # 0106 job authority: routine-only, like the five above
    "job_operations",
    "job_run_lineage",  # job lineage: routine-only
    "job_spawn_policy",
    "job_system_scopes",
)
_ROUTINES = (
    "bam_auth.admission_capture_v1(text,text,text,uuid)",
    "bam_auth.apply_lease_mutation_v1(uuid,uuid,uuid,integer,text,bigint,bigint,text,bigint,"
    "timestamptz,timestamptz,integer,integer,integer,integer,boolean,text,integer,text,text,text,"
    "text,text,bigint,timestamptz,timestamptz)",
)
_checked: weakref.WeakKeyDictionary[Any, bool] = weakref.WeakKeyDictionary()


@dataclass(frozen=True)
class DatabaseExecutionBoundary:
    """Callable `(session, context) -> None` suitable for `prepare_customer_session`."""

    def __call__(self, session: Session, context: CustomerContext) -> None:
        root = session.get_transaction()
        if root is None or not session.in_transaction() or not session.is_active:
            raise _refuse("no transaction")
        binding = session.info.get("fixed_principal_binding")
        if (
            binding is None
            or binding.purpose not in (PrincipalPurpose.COMMAND, PrincipalPurpose.PRIVATE)
            or str(binding.tenant_id) != context.tenant_id
        ):
            raise _refuse("no fixed binding / wrong purpose or tenant")
        if _checked.get(root):
            return
        try:
            receipt = current_receipt(session, context)  # exact C0 for THIS root (local, no SQL)
        except Exception:
            raise _refuse("C0 receipt missing") from None
        if receipt.binding != binding:
            raise _refuse("C0 receipt binding mismatch")
        try:
            row = probe_command_boundary(session, _NO_WRITE, _ROUTINES)
        except Exception:
            raise _refuse("boundary probe query failed") from None
        privileged, owns, table_dml, col_update, col_insert, routines_ok, found = row
        if (
            privileged is not False
            or owns is not False
            or table_dml is not False
            or col_update is not False
            or col_insert is not False
            or routines_ok is not True
            or found != len(_NO_WRITE)
        ):
            raise _refuse(
                "principal privileged/owns/direct DML/column UPDATE or routine EXECUTE missing or authority table count wrong"
            )
        try:  # R-F1-004: the legacy shared role must NOT be able to write the authority tables directly
            from sbam_api.db.boundary_probe import legacy_runtime_can_write

            legacy_open = legacy_runtime_can_write(session, _LEGACY_ROLE, _NO_WRITE)
        except Exception:
            raise _refuse("legacy sbam_app probe failed") from None
        if legacy_open:
            raise _refuse("legacy sbam_app can still write authority tables (run activate_routing)")
        try:  # EVERY authority routine IS the reviewed source (registry; one batched query, once per root)
            from sqlalchemy import text  # noqa: TID251 - fixed catalog query, no input

            from sbam_api.db.routine_registry import DRIFT_QUERY, drift_from_rows

            rows = [tuple(r) for r in session.execute(text(DRIFT_QUERY)).all()]
            drift = drift_from_rows(rows)  # type: ignore[arg-type]
        except Exception:
            raise _refuse("routine registry probe failed") from None
        if drift.changed or drift.unexpected:
            raise _refuse(
                f"authority routine drift: changed={drift.changed} unexpected={drift.unexpected}"
            )
        required = {"bam_auth.apply_lease_mutation_v1", "bam_auth.admission_capture_v1"}
        if required & set(drift.missing):
            raise _refuse(
                f"required authority routine missing: {sorted(required & set(drift.missing))}"
            )
        try:  # R-F1-003: the running lease routine BODY also matches the reviewed source (in addition to the
            # registry drift above; keeps both drift checks from the two merged lines)
            from sbam_api.db.auth_lease_sql import lease_body_matches

            lease_ok = lease_body_matches(session)
        except Exception:
            raise _refuse("lease body probe failed") from None
        if not lease_ok:
            raise _refuse("lease routine body drift")
        _checked[root] = True


class FileLeaseRecoveryFence:
    """Reads the deployment controller's recovery lease; see module doc."""

    MAX_PERMIT = timedelta(seconds=30)

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)

    def __call__(self, context: CustomerContext, clock: Any) -> RecoveryPermit:
        try:
            fd = os.open(
                self._path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
            )  # one open: no stat/read TOCTOU
            try:
                info = os.fstat(fd)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
                    or info.st_uid != os.geteuid()
                    or info.st_size > 4096
                ):
                    raise ValueError("lease file permissions")
                with os.fdopen(fd, "r", encoding="utf-8", closefd=False) as handle:
                    data = json.loads(handle.read())
            finally:
                os.close(fd)
            valid_until = datetime.fromisoformat(data["valid_until"])
            deployment, generation = data["deployment_id"], data["generation"]
            if valid_until.utcoffset() is None or type(generation) is not int:
                raise ValueError("lease shape")
            now = clock()
            expiry = min(valid_until.astimezone(UTC), now + self.MAX_PERMIT)
            if expiry <= now:
                raise ValueError("lease expired")
            return RecoveryPermit(context, deployment, generation, expiry)
        except Exception:
            raise CustomerAdapterUnavailableError("recovery fence unavailable") from None
