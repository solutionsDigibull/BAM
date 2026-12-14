"""Principal-keyed, bounded, lazily created connection pools for fixed tenant LOGINs (M3).

Every pool belongs to exactly one immutable `PrincipalBinding` (tenant, LOGIN, database, credential
generation, purpose). There is no universal authenticated pool identity, no `SET ROLE`, and no
fallback to a shared application role: a missing, retired, revoked or ambiguous binding raises
`PrincipalUnavailableError` and the request fails closed.

* Tenant authority comes from the verified server-side caller (`checkout(tenant_id, purpose)`); the
  directory maps it to the one ACTIVE binding the trusted component grant allows. Nothing here reads
  a request field.
* Every physical connection is admitted by the process ceiling AND the shared budget before any
  credential is issued; admission is released when the socket closes (pool close/invalidate), so the
  global budget counts real sockets, not pools. Exhaustion first reclaims idle least-recently-used
  pools of other principals, then fails fast.
* Credentials are issued per physical connection by the component issuer (short lived capability);
  a pool never stores a password.
* Every transaction re-verifies the SQL identity (`session_user`, registry mapping, generation,
  purpose, NOSUPERUSER/NOBYPASSRLS/no memberships/no owned objects) through `verify_principal`, so a
  retired or rotated principal stops being usable at the next transaction even on a warm socket.
* Rotation/retirement: `retire(binding)` closes idle sockets, marks checked-out ones for closure at
  check-in, and asks the injected lifecycle adapter (separate privileged identity, never this
  runtime login) to terminate any remaining backends of the old LOGIN.
"""

import logging
import threading
import time
import uuid
import weakref
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import psycopg
from sbam_api.db.session import API_TIMEOUTS, Timeouts, make_engine
from sbam_api.tenancy.connection_budget import (
    PROCESS_CONNECTION_CEILING,
    ConnectionBudgetExceededError,
    PrincipalConnectionBudget,
)
from sbam_api.tenancy.physical_close import PhysicalCloseGuard
from sbam_api.tenancy.principal_sessions import (
    PrincipalBinding,
    PrincipalCapability,
    PrincipalPurpose,
    PrincipalUnavailableError,
    verify_principal,
)
from sqlalchemy import Connection, Engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import ConnectionPoolEntry, QueuePool

log = logging.getLogger("sbam_api.principal_pools")


class BindingDirectory(Protocol):
    def resolve(self, tenant_id: uuid.UUID, purpose: PrincipalPurpose) -> PrincipalBinding:
        """The single current binding for the tenant/purpose; raise PrincipalUnavailableError."""
        ...


class LifecycleTerminator(Protocol):
    def terminate(self, login: str) -> int:
        """Terminate remaining backends of a retired LOGIN (separate privileged identity)."""
        ...


@dataclass(frozen=True, slots=True)
class PoolConfig:
    pool_size: int = 1
    max_overflow: int = 1
    pool_timeout: float = 2.0
    recycle_seconds: int = 900
    idle_seconds: float = 120.0  # an unused pool is disposed after this long
    max_pools: int = 64

    def __post_init__(self) -> None:
        if not (1 <= self.pool_size <= 8 and 0 <= self.max_overflow <= 8 and self.max_pools >= 1):
            raise ValueError("small explicit per-principal pool bounds required")
        if self.idle_seconds <= 0 or self.pool_timeout <= 0:
            raise ValueError("positive idle/pool timeouts required")


class StaticDirectory:
    """Explicit allowlist directory: (tenant, purpose) -> binding; the newest generation wins."""

    def tenants(self, purpose: PrincipalPurpose) -> list[uuid.UUID]:
        """Tenants that have a binding for `purpose`, sorted: the registry, not a database read."""
        return sorted({b.tenant_id for b in self._bindings() if b.purpose is purpose}, key=str)

    def __init__(self, bindings: Callable[[], frozenset[PrincipalBinding]]) -> None:
        self._bindings = bindings

    def resolve(self, tenant_id: uuid.UUID, purpose: PrincipalPurpose) -> PrincipalBinding:
        best: PrincipalBinding | None = None
        for binding in self._bindings():
            if binding.tenant_id == tenant_id and binding.purpose is purpose:
                if best is None or binding.credential_generation > best.credential_generation:
                    best = binding
        if best is None:
            raise PrincipalUnavailableError("database principal binding unavailable")
        return best


def default_connect(timeouts: Timeouts) -> Callable[[PrincipalCapability], Any]:
    def connect(capability: PrincipalCapability) -> Any:
        url = capability.url
        return psycopg.connect(
            host=url.host,
            port=url.port,
            dbname=url.database,
            user=url.username,
            password=url.password,
            connect_timeout=2,
            options=timeouts.options(),
            sslmode=str(url.query.get("sslmode", "verify-full")),
            sslrootcert=str(url.query["sslrootcert"]) if "sslrootcert" in url.query else None,
        )

    return connect


@dataclass(slots=True, weakref_slot=True)
class _Pool:
    binding: PrincipalBinding
    engine: Engine
    last_used: float
    retired: bool = False
    in_use: int = 0
    sockets: dict[int, tuple[ExitStack, list[Any], Any]] = field(default_factory=dict)
    # Sockets whose physical close could not be verified: admission stays counted, handle held.
    uncertain: dict[int, tuple[ExitStack, list[Any], Any]] = field(default_factory=dict)
    guard: PhysicalCloseGuard | None = None


class PrincipalPoolManager:
    def __init__(
        self,
        *,
        directory: BindingDirectory,
        issue: Callable[[PrincipalBinding], PrincipalCapability],
        shared_budget: PrincipalConnectionBudget | None = None,
        config: PoolConfig | None = None,
        connect: Callable[[PrincipalCapability], Any] | None = None,
        terminator: LifecycleTerminator | None = None,
        timeouts: Timeouts = API_TIMEOUTS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.directory, self.issue = directory, issue
        self.shared_budget = shared_budget
        self.config = config or PoolConfig()
        self._connect = connect or default_connect(timeouts)
        self.terminator = terminator
        self.clock = clock
        self._lock = threading.RLock()
        self._pools: dict[PrincipalBinding, _Pool] = {}
        self._retired: list[_Pool] = []
        self._closed = False

    # -- admission -----------------------------------------------------------------------------

    def _dial(self, pool: _Pool) -> Any:
        binding = pool.binding
        raw: Any = None
        stack = ExitStack()
        leases: list[Any] = (
            []
        )  # the ACTUAL lease objects: retained, never GC-finalized, when unsure
        try:
            try:
                leases.append(
                    stack.enter_context(PROCESS_CONNECTION_CEILING.admit(binding.tenant_id))
                )
                if self.shared_budget is not None:
                    leases.append(stack.enter_context(self.shared_budget.admit(binding.tenant_id)))
            except ConnectionBudgetExceededError:
                stack.close()
                stack, leases = ExitStack(), []
                if self._reclaim(except_binding=binding) == 0:
                    raise
                leases.append(
                    stack.enter_context(PROCESS_CONNECTION_CEILING.admit(binding.tenant_id))
                )
                if self.shared_budget is not None:
                    leases.append(stack.enter_context(self.shared_budget.admit(binding.tenant_id)))
            capability = self.issue(binding)  # per physical connection; outside any SQL transaction
            if capability.binding != binding or capability.url.password is None:
                raise PrincipalUnavailableError("database credential scope mismatch")
            now = datetime.now(UTC)
            if not capability.issued_at <= now < capability.expires_at:
                raise PrincipalUnavailableError("database capability expired or invalid")
            raw = self._connect(capability)
            # Register the live socket at ONCE, before any configuration or cancellation point: from
            # here on every failure is a failure of a connection that really exists.
            pool.sockets[id(raw)] = (stack, leases, raw)
            if pool.guard is not None:
                pool.guard.watch(raw)
            # DISCARD ALL at check-in deallocates server-side prepared statements; the driver must
            # not cache any (it would reuse a statement the server no longer has).
            raw.prepare_threshold = None
        except BaseException as primary:
            cleanup_uncertain = False
            try:
                if raw is not None:
                    # All exception classes after connect share physical cleanup. A typed
                    # provider error is not evidence that no socket was created.
                    self._abandon(pool, raw)
                    cleanup_uncertain = id(raw) in pool.uncertain or id(raw) in pool.sockets
                else:
                    stack.close()
            except BaseException:
                cleanup_uncertain = True
                for lease in leases:
                    lease.retain()
                if raw is not None:
                    pool.uncertain[id(raw)] = pool.sockets.pop(id(raw), (stack, leases, raw))
            if not isinstance(primary, Exception):
                if cleanup_uncertain:
                    BaseException.add_note(
                        primary, "database creator cleanup uncertain; capacity retained"
                    )
                raise
        else:
            return raw
        # Raise outside the provider/driver except: private exception text must not
        # survive in __context__, even when a caller inspects the fixed refusal.
        raise PrincipalUnavailableError("database principal connection unavailable") from None

    @staticmethod
    def _abandon(pool: _Pool, raw: Any) -> None:
        guard = pool.guard
        try:
            if guard is not None:
                guard.close(raw)
            else:  # no guard (cannot happen for pools made here): keep the handle, do not guess
                pool.uncertain[id(raw)] = pool.sockets.pop(id(raw))
        except BaseException:  # noqa: S110 - PhysicalCloseError: retained by on_uncertain already
            pass

    def _reclaim(self, *, except_binding: PrincipalBinding) -> int:
        """Dispose idle least-recently-used pools of other principals to free budget."""
        freed = 0
        with self._lock:
            candidates = sorted(
                (p for p in self._pools.values() if p.binding != except_binding and p.in_use == 0),
                key=lambda p: p.last_used,
            )
        for pool in candidates:
            if pool.sockets:
                self._dispose(pool)
                freed += 1
                break
        return freed

    # -- pool lifecycle ------------------------------------------------------------------------

    def _make(self, binding: PrincipalBinding) -> _Pool:
        pool = _Pool(binding, None, self.clock())  # type: ignore[arg-type]
        cfg = self.config
        engine = make_engine(
            "postgresql+psycopg://",
            connect_args={},  # the creator dials; options/timeouts are applied there
            creator=lambda: self._dial(pool),
            poolclass=QueuePool,
            pool_size=cfg.pool_size,
            max_overflow=cfg.max_overflow,
            pool_timeout=cfg.pool_timeout,
            pool_recycle=cfg.recycle_seconds,
        )
        pool.engine = engine
        weak = weakref.ref(pool)

        def _on_closed(dbapi: Any) -> None:
            # Called by the guard only AFTER the driver close was verified (the pool "close" event
            # fires BEFORE the driver call and is not a receipt): now admission may be released.
            owner = weak()
            if owner is None:
                return
            entry = owner.sockets.pop(id(dbapi), None)
            if entry is not None:
                entry[0].close()
                if owner.guard is not None and owner.guard.confirmed(dbapi):
                    owner.guard.forget(dbapi)

        def _on_uncertain(dbapi: Any) -> None:
            owner = weak()
            if owner is None:
                return
            entry = owner.sockets.pop(id(dbapi), None) or owner.uncertain.get(id(dbapi))
            if entry is None:
                return
            for lease in entry[1]:
                lease.retain()  # terminal: this admission is never returned on a guess
            owner.uncertain[id(dbapi)] = entry  # the unknown socket stays referenced and counted

        pool.guard = PhysicalCloseGuard(engine, on_closed=_on_closed, on_uncertain=_on_uncertain)

        @event.listens_for(engine, "checkin")
        def _checkin(dbapi: Any, record: ConnectionPoolEntry) -> None:
            owner = weak()
            if owner is not None and owner.retired:
                record.invalidate()  # a retired principal's socket never returns to service

        @event.listens_for(engine, "reset")
        def _reset(dbapi: Any, record: ConnectionPoolEntry, reset_state: Any) -> None:
            # A pooled socket must not carry session state (GUCs, temp objects, prepared
            # statements) into the next request of the same principal.
            try:
                dbapi.rollback()
                dbapi.autocommit = True
                try:
                    dbapi.execute("DISCARD ALL")
                finally:
                    dbapi.autocommit = False
            except Exception:  # an unclean socket is closed, never reused
                record.invalidate()

        @event.listens_for(engine, "begin")
        def _begin(connection: Connection) -> None:
            owner = weak()
            if owner is None or owner.retired:
                raise PrincipalUnavailableError("database principal context closed or refused")
            verify_principal(connection, owner.binding)

        return pool

    def _pool_for(self, binding: PrincipalBinding) -> _Pool:
        with self._lock:
            if self._closed:
                raise PrincipalUnavailableError("database principal pools are closed")
            pool = self._pools.get(binding)
            if pool is not None:
                return pool
            # A newer generation supersedes older pools of the same tenant+purpose.
            for existing in list(self._pools.values()):
                old = existing.binding
                if (
                    old.tenant_id == binding.tenant_id
                    and old.purpose is binding.purpose
                    and old.credential_generation < binding.credential_generation
                ):
                    self._retire_locked(existing)
            if len(self._pools) >= self.config.max_pools:
                idle = sorted(
                    (p for p in self._pools.values() if p.in_use == 0), key=lambda p: p.last_used
                )
                if not idle:
                    raise PrincipalUnavailableError("database principal pool capacity exhausted")
                self._dispose_locked(idle[0])
            pool = self._make(binding)
            self._pools[binding] = pool
            return pool

    # -- public API ----------------------------------------------------------------------------

    def checkout(self, tenant_id: uuid.UUID, purpose: PrincipalPurpose) -> Session:
        """A Session on the tenant's own fixed LOGIN; the caller closes it (releases the socket)."""
        if not isinstance(tenant_id, uuid.UUID) or not tenant_id.int:
            raise PrincipalUnavailableError("trusted tenant required for database access")
        if not isinstance(purpose, PrincipalPurpose):
            raise PrincipalUnavailableError("explicit database purpose required")
        binding = self.directory.resolve(tenant_id, purpose)
        if binding.tenant_id != tenant_id or binding.purpose is not purpose:
            raise PrincipalUnavailableError("database principal binding mismatch")
        pool = self._pool_for(binding)
        with self._lock:
            pool.in_use += 1
            pool.last_used = self.clock()
        session = _PooledSession(pool, self, bind=pool.engine, expire_on_commit=False)
        session.info["tenant_id"] = binding.tenant_id
        session.info["fixed_principal_binding"] = binding
        return session

    @contextmanager
    def session(self, tenant_id: uuid.UUID, purpose: PrincipalPurpose) -> Iterator[Session]:
        session = self.checkout(tenant_id, purpose)
        try:
            yield session
        finally:
            session.close()

    def _release(self, pool: _Pool) -> None:
        with self._lock:
            pool.in_use = max(0, pool.in_use - 1)
            pool.last_used = self.clock()

    def evict_idle(self) -> int:
        """Dispose pools unused for `idle_seconds`; their sockets free the shared budget."""
        now, victims = self.clock(), []
        with self._lock:
            for pool in list(self._pools.values()):
                if pool.in_use == 0 and now - pool.last_used >= self.config.idle_seconds:
                    victims.append(pool)
            for pool in victims:
                self._dispose_locked(pool)
        return len(victims)

    def retire(self, binding: PrincipalBinding) -> int:
        """Rotation/revocation: close idle sockets, fence busy ones, terminate old backends."""
        with self._lock:
            pool = self._pools.get(binding)
            if pool is not None:
                return self._retire_locked(pool)
        # Unknown here (another process, or already evicted): still ask for backend termination.
        return self.terminator.terminate(binding.login) if self.terminator is not None else 0

    def _retire_locked(self, pool: _Pool) -> int:
        pool.retired = True
        self._pools.pop(pool.binding, None)
        self._retired.append(pool)
        pool.engine.dispose()  # closes idle sockets; busy ones close at check-in (fenced)
        if self.terminator is None:
            return 0
        try:
            return self.terminator.terminate(pool.binding.login)
        except Exception:
            log.warning("old principal backend termination failed")
            return 0

    def _dispose_locked(self, pool: _Pool) -> None:
        self._pools.pop(pool.binding, None)
        pool.engine.dispose()
        if pool.uncertain:  # unverified sockets keep counting: never forget a pool holding one
            self._retired.append(pool)

    def _dispose(self, pool: _Pool) -> None:
        with self._lock:
            self._dispose_locked(pool)

    def stats(self) -> Mapping[str, int]:
        with self._lock:
            # A retired pool leaves the books only when its last socket is verifiably closed.
            self._retired = [p for p in self._retired if p.uncertain or p.sockets or p.in_use]
            return {
                "pools": len(self._pools),
                "retired_pools": len(self._retired),
                "sockets": sum(
                    len(p.sockets) + len(p.uncertain)
                    for p in (*self._pools.values(), *self._retired)
                ),
                "uncertain": sum(len(p.uncertain) for p in (*self._pools.values(), *self._retired)),
                "in_use": sum(p.in_use for p in (*self._pools.values(), *self._retired)),
            }

    def close(self) -> None:
        with self._lock:
            self._closed = True
            everything = (*self._pools.values(), *self._retired)
            for pool in everything:
                pool.retired = True
                pool.engine.dispose()
            self._pools.clear()
            # Pools holding an unverified socket stay referenced and counted (no "0 sockets").
            self._retired = [p for p in everything if p.uncertain or p.sockets or p.in_use]


class _PooledSession(Session):
    """A Session that reports its release to the manager and refuses to be rebound."""

    def __init__(self, pool: _Pool, manager: PrincipalPoolManager, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._pool, self._manager, self._released = pool, manager, False

    def close(self) -> None:
        try:
            super().close()
        finally:
            if not self._released:
                self._released = True
                self._manager._release(self._pool)
