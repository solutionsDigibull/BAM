"""Request-to-principal routing (M3): `BAM_DB_ROUTING=off|shadow|on`.

* `off`  : legacy shared application engine (unchanged).
* `shadow`: legacy sessions serve the request; additionally a bounded, read-only probe proves the
  tenant's fixed LOGIN could serve it (resolve, connect, identity verification). Probe outcomes are
  counters only: no SQL text, rows, tenant data or credentials are logged.
* `on`   : every session is a pooled session of the request tenant's own fixed LOGIN. There is NO
  legacy engine in this mode: a tenantless, unbound or unavailable request fails closed (503). No
  `sbam_app` fallback, no `SET ROLE`, no caller-supplied tenant.
"""

import logging
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from sbam_api.tenancy.principal_pools import PrincipalPoolManager
from sbam_api.tenancy.principal_sessions import PrincipalPurpose, PrincipalUnavailableError

log = logging.getLogger("sbam_api.db_routing")


# Background (worker) code has no request holder: its verified tenant comes from the activity input
# via `worker_tenant_scope`, and its purpose is always JOB. Nothing else sets this.
_WORKER_TENANT: ContextVar[uuid.UUID | None] = ContextVar("worker_tenant", default=None)


@contextmanager
def worker_tenant_scope(tenant_id: uuid.UUID) -> Iterator[None]:
    if not isinstance(tenant_id, uuid.UUID) or not tenant_id.int:
        raise PrincipalUnavailableError("trusted tenant required for worker database access")
    token = _WORKER_TENANT.set(tenant_id)
    try:
        yield
    finally:
        _WORKER_TENANT.reset(token)


class RoutingMode(StrEnum):
    OFF = "off"
    SHADOW = "shadow"
    ON = "on"


MAX_SHADOW_KEYS = 4096  # (tenant, purpose) probe timestamps kept; far above any real tenant count


class ShadowCounters:
    def __init__(self, max_keys: int = MAX_SHADOW_KEYS) -> None:
        self.ok = self.mismatch = self.skipped = 0
        # Insertion order is timestamp order (a refreshed key is re-inserted last), oldest first.
        self._last: dict[tuple[uuid.UUID, PrincipalPurpose], float] = {}
        self._max_keys = max(1, max_keys)
        self._lock = threading.Lock()

    def due(self, tenant: uuid.UUID, purpose: PrincipalPurpose, every: float) -> bool:
        key = (tenant, purpose)
        now = time.monotonic()
        with self._lock:
            last = self._last.get(key)
            if last is not None and now - last < every:
                self.skipped += 1
                return False
            self._last.pop(key, None)  # re-inserted last below, so the dict stays oldest-first
            while len(self._last) >= self._max_keys:
                del self._last[next(iter(self._last))]  # worst case: probed one interval early
            self._last[key] = now
            return True


class RoutedSessions(sessionmaker[Session]):
    """A sessionmaker whose sessions come from the verified request tenant's own principal pool."""

    def __init__(
        self,
        manager: PrincipalPoolManager,
        *,
        mode: RoutingMode,
        legacy: sessionmaker[Session] | None = None,
        shadow_interval: float = 30.0,
    ) -> None:
        if mode is RoutingMode.OFF:
            raise ValueError("RoutedSessions is only used for shadow/on")
        if (mode is RoutingMode.SHADOW) != (legacy is not None):
            raise ValueError("shadow needs the legacy factory; on must not have one")
        super().__init__(class_=Session, expire_on_commit=False)
        self.manager, self.mode, self.legacy = manager, mode, legacy
        self.shadow_interval = shadow_interval
        self.counters = ShadowCounters()

    # Context supplied by the request holder (verified token tenant + route purpose).
    def _context(self) -> tuple[uuid.UUID | None, PrincipalPurpose]:
        from sbam_api.core.request_session import current_route

        worker = _WORKER_TENANT.get()
        if worker is not None:
            return worker, PrincipalPurpose.JOB  # background work is never COMMAND/PRIVATE
        return current_route()

    def job_tenants(self) -> list[uuid.UUID]:
        """Tenants a background job can serve: those with a JOB binding in the trusted registry."""
        directory = self.manager.directory
        tenants = getattr(directory, "tenants", None)
        if tenants is None:
            raise PrincipalUnavailableError("job tenant listing unavailable")
        found: list[uuid.UUID] = tenants(PrincipalPurpose.JOB)
        return found

    def for_tenant(self, tenant_id: uuid.UUID, purpose: PrincipalPurpose) -> Session:
        """Explicit scope for workers/jobs that hold a verified tenant outside a request."""
        return self.manager.checkout(tenant_id, purpose)

    def __call__(self, **local_kw: Any) -> Session:
        tenant, purpose = self._context()
        if self.mode is RoutingMode.SHADOW:
            legacy = self.legacy
            if legacy is None:
                raise PrincipalUnavailableError("shadow routing has no legacy factory")
            if tenant is not None and self.counters.due(tenant, purpose, self.shadow_interval):
                self._shadow(tenant, purpose)
            return legacy(**local_kw)
        if tenant is None:
            raise PrincipalUnavailableError(
                "tenant-scoped database access requires a verified tenant"
            )
        return self.manager.checkout(tenant, purpose)

    def _shadow(self, tenant: uuid.UUID, purpose: PrincipalPurpose) -> None:
        try:
            with self.manager.session(tenant, purpose) as probe:
                probe.connection()  # begin verifies the SQL identity; nothing is read or written
            self.counters.ok += 1
        except Exception:  # shadow never changes the request outcome and never logs detail
            self.counters.mismatch += 1
            log.warning("db routing shadow: principal unavailable")
