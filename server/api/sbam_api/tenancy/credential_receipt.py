"""Pooled C0 credential receipt: one executed verification, tied to the exact root (M3/M6).

`bam_auth.assert_credential_v1` (69a986, db/auth_command_sql.py) takes the registry C0 SHARE guard
and proves the CURRENT authenticated LOGIN/OID/tenant/database/generation/purpose mapping. It runs
ONCE, first, on the already-open pooled Session's root. This module records what it returned in a
receipt that is tied to that exact root object, connection and backend, never to `session.info`
(a dictionary is not proof) and never reused by a later transaction:

* `acquire_credential_receipt(session, binding)` executes the SQL function (the caller must hold
  EXECUTE on it: reviewed allowlist, not granted here) and verifies every returned field against
  the trusted `PrincipalBinding` of the pool, never against request data.
* `assert_credential_held(session, context)` is the LOCAL assertion the central adapters call
  later: same root object, same connection, same backend, root still active, binding not expired.
  It issues no SQL, takes no lock and makes no RPC; anything else fails closed.
* The receipt dies with its root: a new root, a rollback/commit, a reconnect or a different Session
  has no receipt, so `assert_credential_held` refuses.
"""

import weakref
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sbam_api.tenancy.principal_sessions import (
    PrincipalBinding,
    PrincipalPurpose,
    PrincipalUnavailableError,
)
from sqlalchemy import text
from sqlalchemy.orm import Session, SessionTransaction

_FAILED = "database credential receipt unavailable"
# The reviewed C0 routine of each joined-command purpose (fixed names; never built from input).
_C0_ROUTINE = {
    PrincipalPurpose.COMMAND: "bam_auth.assert_credential_v1",
    PrincipalPurpose.PRIVATE: "bam_auth.assert_private_credential_v1",
    PrincipalPurpose.JOB: "bam_auth.assert_job_credential_v1",  # db/auth_job_sql.py (the run-grant authority)
}


@dataclass(frozen=True)
class CredentialReceipt:
    binding: PrincipalBinding
    role_oid: int
    backend_pid: int
    transaction_id: str
    checked_at: datetime
    binding_valid_until: datetime


@dataclass
class _Held:
    receipt: CredentialReceipt
    connection: Any  # the SQLAlchemy Connection of the root
    connection_root: Any  # the Connection's OWN root transaction object (low-level commit/begin)
    dbapi: Any  # the driver connection (reconnect detection)
    root: weakref.ReferenceType[SessionTransaction]


# Keyed by the root SessionTransaction OBJECT: a different root can never find it.
_HELD: "weakref.WeakKeyDictionary[SessionTransaction, _Held]" = weakref.WeakKeyDictionary()


def _backend_pid(dbapi: Any) -> int:
    info = getattr(dbapi, "info", None)
    pid = getattr(info, "backend_pid", None)
    if type(pid) is not int or pid <= 0:
        raise PrincipalUnavailableError(_FAILED)
    return pid


def acquire_credential_receipt(session: Session, binding: PrincipalBinding) -> CredentialReceipt:
    """Run C0 once on the session's active root and record the receipt. Fails closed on anything.
    Each joined-command purpose proves ONLY its own binding (COMMAND, PRIVATE and JOB have separate
    routines); READ has none."""
    if binding.purpose not in _C0_ROUTINE:
        raise PrincipalUnavailableError(_FAILED)
    root = session.get_transaction()
    if (
        root is None
        or root.nested
        or not session.in_transaction()
        or not session.is_active
        or session.in_nested_transaction()  # get_transaction() is the OUTER root inside a SAVEPOINT
    ):
        raise PrincipalUnavailableError(_FAILED)
    if root in _HELD:
        raise PrincipalUnavailableError(_FAILED)  # one verification per root, never re-run
    try:
        connection = session.connection()
        if connection.in_nested_transaction() or not connection.in_transaction():
            raise PrincipalUnavailableError(_FAILED)
        connection_root = connection.get_transaction()
        oid = connection.execute(
            text("SELECT oid FROM pg_catalog.pg_roles WHERE rolname=session_user")
        ).scalar_one()
        row = connection.execute(
            text(
                "SELECT role_oid,login,database_name,tenant_id,credential_generation,purpose,"
                "backend_pid,transaction_id::text,checked_at,binding_valid_until "
                "FROM " + _C0_ROUTINE[binding.purpose] + "(:t,:g,:l,:o,:d)"
            ),
            {
                "t": binding.tenant_id,
                "g": binding.credential_generation,
                "l": binding.login,
                "o": oid,
                "d": binding.database,
            },
        ).one()
        dbapi = connection.connection.dbapi_connection
        pid = _backend_pid(dbapi)
        if (
            row[0] != oid
            or row[1] != binding.login
            or row[2] != binding.database
            or row[3] != binding.tenant_id
            or row[4] != binding.credential_generation
            or row[5] != binding.purpose.value
            or row[6] != pid
        ):
            raise PrincipalUnavailableError(_FAILED)
        valid_until = row[9]
        if valid_until.tzinfo is None or datetime.now(UTC) >= valid_until:
            raise PrincipalUnavailableError(_FAILED)
    except PrincipalUnavailableError:
        raise
    except Exception:
        # Driver/SQL text (fixed 28000 or otherwise) never reaches callers or logs here.
        raise PrincipalUnavailableError(_FAILED) from None
    receipt = CredentialReceipt(binding, int(oid), pid, str(row[7]), row[8], valid_until)
    _HELD[root] = _Held(receipt, connection, connection_root, dbapi, weakref.ref(root))
    return receipt


def assert_credential_held(session: Session, context: object) -> None:
    """LOCAL proof that C0 was verified on THIS session's current root and is still in force.

    No SQL, no lock, no RPC; returns nothing (adapter contract: callable(session, context) -> None).
    `context` is not an authority, but it MUST name the tenant of the verified receipt: a request
    for any other tenant is refused before any R0 query can start."""
    current_receipt(session, context)


def current_receipt(session: Session, context: object) -> CredentialReceipt:
    """As `assert_credential_held`, returning the receipt for callers that need its fields."""
    root = session.get_transaction()
    if root is None or not session.in_transaction() or not session.is_active:
        raise PrincipalUnavailableError(_FAILED)
    held = _HELD.get(root)
    if held is None or held.root() is not root:
        raise PrincipalUnavailableError(_FAILED)
    tenant = getattr(context, "tenant_id", None)
    if tenant is None or str(tenant) != str(held.receipt.binding.tenant_id):
        raise PrincipalUnavailableError(_FAILED)  # the context must match the verified credential
    try:
        connection = session.connection()
        dbapi = connection.connection.dbapi_connection
        if (
            connection is not held.connection
            or not connection.in_transaction()
            or connection.get_transaction() is not held.connection_root
            or dbapi is not held.dbapi
            or connection.closed
            or _backend_pid(dbapi) != held.receipt.backend_pid
        ):
            raise PrincipalUnavailableError(_FAILED)
    except PrincipalUnavailableError:
        raise
    except Exception:
        raise PrincipalUnavailableError(_FAILED) from None
    if datetime.now(UTC) >= held.receipt.binding_valid_until:
        raise PrincipalUnavailableError(_FAILED)
    return held.receipt
