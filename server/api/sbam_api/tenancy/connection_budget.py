"""Nonblocking shared connection admission. No credentials, SQL or warm tenant pools."""

import os
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass


class ConnectionBudgetExceededError(RuntimeError):
    """Admission refused before credential delivery or database work."""


@dataclass(frozen=True, slots=True)
class ConnectionBudgetState:
    active: int
    active_tenants: int
    limit: int
    per_tenant_limit: int


@dataclass(slots=True)
class ConnectionBudgetLease:
    """Admission cannot be recycled when owned connection cleanup is uncertain.

    Retention is terminal for this admission. Recovery requires verified operator/process
    lifecycle handling; a later request cannot assert that an old socket was closed.
    """

    _retained: bool = False

    def retain(self) -> None:
        self._retained = True


class PrincipalConnectionBudget:
    """Share one instance among every principal provider in an allocated process group.

    Reject reuse across fork: copied counters/locks cannot enforce the parent's budget.
    This does not enforce a cluster-wide PostgreSQL limit or reserve vendor connections.
    """

    def __init__(self, *, limit: int, per_tenant_limit: int) -> None:
        if (
            type(limit) is not int
            or not 1 <= limit <= 32
            or type(per_tenant_limit) is not int
            or not 1 <= per_tenant_limit <= limit
        ):
            raise ValueError("explicit positive process and tenant allocations <=32 required")
        self._limit, self._per_tenant_limit = limit, per_tenant_limit
        self._pid = os.getpid()
        self._lock = threading.Lock()
        self._active = 0
        self._tenants: dict[uuid.UUID, int] = {}

    def _same_process(self) -> None:
        if os.getpid() != self._pid:
            raise ConnectionBudgetExceededError("connection budget cannot be inherited across fork")

    def snapshot(self) -> ConnectionBudgetState:
        self._same_process()
        with self._lock:
            return ConnectionBudgetState(
                self._active,
                len(self._tenants),
                self._limit,
                self._per_tenant_limit,
            )

    @contextmanager
    def admit(self, tenant_id: uuid.UUID) -> Iterator[ConnectionBudgetLease]:
        if not isinstance(tenant_id, uuid.UUID) or not tenant_id.int:
            raise ValueError("nonzero tenant UUID required for connection admission")
        self._same_process()  # Before touching a potentially inherited locked mutex.
        with self._lock:
            tenant_count = self._tenants.get(tenant_id, 0)
            if self._active >= self._limit or tenant_count >= self._per_tenant_limit:
                raise ConnectionBudgetExceededError(
                    "database principal connection budget exhausted"
                )
            self._active += 1
            self._tenants[tenant_id] = tenant_count + 1
        lease = ConnectionBudgetLease()
        try:
            yield lease
        finally:
            self._same_process()
            with self._lock:
                if not lease._retained:
                    self._active -= 1
                    remaining = self._tenants[tenant_id] - 1
                    if remaining:
                        self._tenants[tenant_id] = remaining
                    else:
                        del self._tenants[tenant_id]


# An invariant ceiling shared even by independently constructed provider objects. A
# deployment must inject a SMALLER common allocation after accounting for all processes
# and vendor/migration/maintenance pools;32 is not an automatic production allocation.
PROCESS_CONNECTION_CEILING = PrincipalConnectionBudget(limit=32, per_tenant_limit=32)
