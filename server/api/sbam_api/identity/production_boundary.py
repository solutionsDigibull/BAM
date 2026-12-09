"""Production execution boundary and externally leased recovery fence for the joined command.

Both are FAIL-CLOSED: anything unexpected raises `CustomerAdapterUnavailableError`.

`DatabaseExecutionBoundary` proves, per pooled root and against the LIVE database, that the session
really is the restricted tenant COMMAND principal the design assumes before any authority SQL runs:
exact C0 receipt for this tenant, COMMAND purpose, not superuser / BYPASSRLS / table owner, EXECUTE on the
reviewed routines, and NO direct write privilege on the lease/journal/binding/epoch/admission tables
(only the row-lock column). A database that has not been through `install_joined_command_interface`
(or that regressed a grant) refuses every command instead of silently running with more power.

`FileLeaseRecoveryFence` reads the recovery lease the deployment controller publishes OUTSIDE SQL
(`{"deployment_id","generation","valid_until"}` JSON, owner-writable only) and returns a permit that is
never valid longer than 30 s nor past the file's own expiry; missing/expired/malformed/loosely-permissioned
files refuse. Failover bumps `generation` there, after fencing/draining old copies.
"""

from __future__ import annotations

import json
import os
import stat
import weakref
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from sbam_api.identity.request_adapters import CustomerAdapterUnavailableError
from sbam_api.identity.session_transactions import CustomerContext, RecoveryPermit
from sbam_api.tenancy.credential_receipt import current_receipt
from sbam_api.tenancy.principal_sessions import PrincipalPurpose

_REFUSED = "customer execution boundary unavailable"
_NO_WRITE = (
    "customer_session_leases",
    "customer_session_operations",
    "tenant_principal_bindings",
    "customer_security_epochs",
    "customer_session_admissions",
)
_ROUTINES = (
    "bam_auth.admission_capture_v1(text,text,text,uuid)",
    "bam_auth.apply_lease_mutation_v1(uuid,uuid,uuid,integer,text,bigint,bigint,text,bigint,"
    "timestamptz,timestamptz,integer,integer,integer,integer,boolean,text,integer,text,text,text,"
    "text,text,bigint,timestamptz,timestamptz)",
)
_PROBE = """
WITH t AS (SELECT c.oid, c.relowner FROM pg_class c
            WHERE c.relnamespace='sbam'::regnamespace AND c.relname = ANY(CAST(:names AS text[])))
SELECT (r.rolsuper OR r.rolbypassrls OR r.rolcreaterole) AS privileged,
       COALESCE((SELECT bool_or(t.relowner=r.oid) FROM t), false) AS owns,
       COALESCE((SELECT bool_or(has_table_privilege(r.oid,t.oid,'INSERT')
                  OR has_table_privilege(r.oid,t.oid,'DELETE')
                  OR has_table_privilege(r.oid,t.oid,'TRUNCATE')) FROM t), true) AS table_dml,
       COALESCE((SELECT bool_or(has_column_privilege(r.oid,t.oid,a.attnum,'UPDATE'))
                   FROM t JOIN pg_attribute a ON a.attrelid=t.oid
                  WHERE a.attnum>0 AND NOT a.attisdropped AND a.attname <> 'updated_at'), true) AS col_update,
       (SELECT bool_and(COALESCE(has_function_privilege(r.oid,to_regprocedure(f),'EXECUTE'),false))
          FROM unnest(CAST(:routines AS text[])) f) AS routines_ok,
       (SELECT count(*) FROM t) AS found
  FROM pg_roles r WHERE r.rolname = current_user
"""
_checked: weakref.WeakKeyDictionary[Any, bool] = weakref.WeakKeyDictionary()


@dataclass(frozen=True)
class DatabaseExecutionBoundary:
    """Callable `(session, context) -> None` suitable for `prepare_customer_session`."""

    def __call__(self, session: Session, context: CustomerContext) -> None:
        root = session.get_transaction()
        if root is None or not session.in_transaction() or not session.is_active:
            raise CustomerAdapterUnavailableError(_REFUSED)
        binding = session.info.get("fixed_principal_binding")
        if (
            binding is None
            or binding.purpose is not PrincipalPurpose.COMMAND
            or str(binding.tenant_id) != context.tenant_id
        ):
            raise CustomerAdapterUnavailableError(_REFUSED)
        if _checked.get(root):
            return
        try:
            receipt = current_receipt(session, context)  # exact C0 for THIS root (local, no SQL)
        except Exception:
            raise CustomerAdapterUnavailableError(_REFUSED) from None
        if receipt.binding != binding:
            raise CustomerAdapterUnavailableError(_REFUSED)
        try:
            row = session.execute(
                text(_PROBE), {"names": list(_NO_WRITE), "routines": list(_ROUTINES)}
            ).one()
        except Exception:
            raise CustomerAdapterUnavailableError(_REFUSED) from None
        privileged, owns, table_dml, col_update, routines_ok, found = row
        if (
            privileged is not False
            or owns is not False
            or table_dml is not False
            or col_update is not False
            or routines_ok is not True
            or found != len(_NO_WRITE)
        ):
            raise CustomerAdapterUnavailableError(_REFUSED)
        _checked[root] = True


class FileLeaseRecoveryFence:
    """Reads the deployment controller's recovery lease; see module doc."""

    MAX_PERMIT = timedelta(seconds=30)

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)

    def __call__(self, context: CustomerContext, clock: Any) -> RecoveryPermit:
        try:
            info = os.stat(self._path, follow_symlinks=False)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
                or info.st_uid != os.geteuid()
            ):
                raise ValueError("lease file permissions")
            data = json.loads(self._path.read_text(encoding="utf-8"))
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
