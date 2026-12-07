"""Maintenance-only binding lifecycle; no password handling or application activation.

The registry and immutable operation receipts are in the same caller-owned transaction.
A return is not a committed result until the caller commits; resolve unknown commit using
that same operation ID. Enrollment never supplies actor or current business authorization.
"""

import uuid
from datetime import datetime

from sbam_api.tenancy.principal_sessions import PrincipalBinding
from sqlalchemy import Connection


def _operation(value: uuid.UUID) -> None:
    if not isinstance(value, uuid.UUID) or not value.int:
        raise ValueError("nonzero operation UUID required")


def register_principal(
    connection: Connection,
    binding: PrincipalBinding,
    *,
    role_oid: int,
    valid_until: datetime,
    operation_id: uuid.UUID,
) -> None:
    """Bind one existing unprivileged LOGIN; SQL validates its actual flags and identity."""
    _operation(operation_id)
    if not isinstance(binding, PrincipalBinding):
        raise ValueError("trusted principal binding required")
    if type(role_oid) is not int or not 0 < role_oid < 2**32:
        raise ValueError("actual PostgreSQL role OID required")
    if not isinstance(valid_until, datetime) or valid_until.utcoffset() is None:
        raise ValueError("aware explicit mapping expiry required")
    if connection.exec_driver_sql("SELECT current_database()").scalar_one() != binding.database:
        raise ValueError("wrong registry database")
    connection.exec_driver_sql(
        "SELECT bam_guard.register_principal(%s,%s::oid,%s,%s,%s,%s,%s)",
        (
            binding.login,
            role_oid,
            binding.tenant_id,
            binding.credential_generation,
            binding.purpose.value,
            valid_until,
            operation_id,
        ),
    )
    # A registered login reaches the binding helpers (and, once provisioned, its table privileges)
    # only through its purpose's shared group: no per-login GRANT exists.
    from sbam_api.tenancy.runtime_groups import enroll_login

    enroll_login(connection, binding, tables=False)


def retire_principal(connection: Connection, *, role_oid: int, operation_id: uuid.UUID) -> None:
    """Retire permanently; waits for the credential guards of earlier SQL transactions.

    This is not a claim all provider calls stopped or every old socket was disconnected.
    The separately privileged lifecycle adapter must disable LOGIN, drain/terminate owned
    backends, evict all process capabilities and reconcile outstanding jobs before closure.
    """
    _operation(operation_id)
    if type(role_oid) is not int or not 0 < role_oid < 2**32:
        raise ValueError("actual PostgreSQL role OID required")
    connection.exec_driver_sql(
        "SELECT bam_guard.retire_principal(%s::oid,%s)", (role_oid, operation_id)
    )
