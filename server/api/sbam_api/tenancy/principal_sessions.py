"""Disabled fixed-login tenant connection boundary for the shared BAM database.

This is database credential isolation, not actor/session authorization. Critical writes
still require the owning guarded command and restricted SQL grants. No routes/DDL/broker
implementation are registered here; the protected mapping helper must be reviewed first.
"""

import re
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sbam_api.db.session import API_TIMEOUTS, make_engine
from sbam_api.tenancy.connection_budget import (
    PROCESS_CONNECTION_CEILING,
    ConnectionBudgetExceededError,
    ConnectionBudgetLease,
    PrincipalConnectionBudget,
)
from sbam_api.tenancy.physical_close import PhysicalCloseGuard
from sqlalchemy import URL, Connection, Engine, event
from sqlalchemy.orm import Session, SessionTransaction
from sqlalchemy.pool import NullPool


class PrincipalPurpose(StrEnum):
    READ = "read"
    JOB = "job"
    COMMAND = "command"
    PRIVATE = "private"


class PrincipalUnavailableError(RuntimeError):
    """Fail-closed database admission; no credential or SQL error details in public errors."""


class PrincipalCleanupError(PrincipalUnavailableError):
    """Redacted cleanup uncertainty, never a claim that capacity was reclaimed."""

    def __init__(self, *, connection_closed: bool) -> None:
        super().__init__("database principal cleanup failed")
        self.connection_closed = connection_closed
        self.capacity_retained = not connection_closed


@dataclass(frozen=True, slots=True)
class PrincipalBinding:
    tenant_id: uuid.UUID
    login: str
    database: str
    credential_generation: int
    purpose: PrincipalPurpose = PrincipalPurpose.READ

    def __post_init__(self) -> None:
        if not isinstance(self.purpose, PrincipalPurpose):
            raise ValueError("explicit database purpose enum required")
        if not isinstance(self.tenant_id, uuid.UUID) or not self.tenant_id.int:
            raise ValueError("trusted tenant UUID required")
        for value in (self.login, self.database):
            if not isinstance(value, str) or re.fullmatch(r"[a-z][a-z0-9_]{0,62}", value) is None:
                raise ValueError("restricted PostgreSQL identifier required")
        if (
            type(self.credential_generation) is not int
            or not 1 <= self.credential_generation < 2**63
        ):
            raise ValueError("positive bounded credential generation required")


@dataclass(frozen=True, slots=True)
class PrincipalCapability:
    binding: PrincipalBinding
    url: URL = field(repr=False)
    issued_at: datetime
    expires_at: datetime


# `owns_relations` is ONE indexed ownership probe (pg_shdepend) covering every owned object kind;
# the three flags after it are kept false so the checked field list is unchanged. `membership` is
# true unless the login belongs to at most its own purpose's inert runtime group.
# No tenant/context GUC or SET ROLE is used. The protected helper reads immutable
# authenticated session_user + role OID mapping and returns zero rows for retired scope.
_CHECK = """SELECT session_user AS login,current_user AS execution_role,
 current_database() AS database,r.rolsuper,r.rolbypassrls,r.rolcreaterole,
 r.rolcreatedb,r.rolreplication,r.rolcanlogin,
 NOT bam_guard.runtime_membership_ok(r.oid,b.purpose) AS membership,
 EXISTS(SELECT 1 FROM pg_catalog.pg_shdepend d
        WHERE d.refclassid='pg_catalog.pg_authid'::pg_catalog.regclass
          AND d.refobjid=r.oid AND d.deptype='o') AS owns_relations,
 false AS owns_schema,false AS owns_routines,false AS owns_database,
 b.tenant_id,b.credential_generation,b.purpose
 FROM pg_catalog.pg_roles r CROSS JOIN bam_guard.tenant_binding() b
 WHERE r.rolname=session_user"""


def verify_principal(connection: Connection, binding: PrincipalBinding) -> None:
    if connection.dialect.name != "postgresql":
        raise PrincipalUnavailableError("fixed tenant principals require PostgreSQL")
    # Namespace hygiene is fixed configuration, never tenant/actor authority.
    connection.exec_driver_sql("SET LOCAL search_path=pg_catalog,pg_temp")
    connection.exec_driver_sql("SET LOCAL row_security=on")
    rows = connection.exec_driver_sql(_CHECK).mappings().all()
    if len(rows) != 1:
        raise PrincipalUnavailableError("database principal mapping is missing or ambiguous")
    row = rows[0]
    if (
        row["login"] != binding.login
        or row["execution_role"] != binding.login
        or row["database"] != binding.database
        or row["tenant_id"] != binding.tenant_id
        or row["credential_generation"] != binding.credential_generation
        or row["purpose"] != binding.purpose.value
        or not row["rolcanlogin"]
        or any(
            row[name]
            for name in (
                "rolsuper",
                "rolbypassrls",
                "rolcreaterole",
                "rolcreatedb",
                "rolreplication",
                "membership",
                "owns_relations",
                "owns_schema",
                "owns_routines",
                "owns_database",
            )
        )
    ):
        raise PrincipalUnavailableError("database principal binding or privilege is incompatible")


def _engine(url: URL) -> Engine:
    return make_engine(
        url.render_as_string(hide_password=False), timeouts=API_TIMEOUTS, poolclass=NullPool
    )


class PrincipalSessions:
    def __init__(
        self,
        *,
        issue: Callable[[PrincipalBinding], PrincipalCapability],
        max_connections: int,
        shared_budget: PrincipalConnectionBudget | None = None,
        factory: Callable[[URL], Engine] = _engine,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if type(max_connections) is not int or not 1 <= max_connections <= 32:
            raise ValueError("explicit bounded process connection allocation required")
        if shared_budget is not None and not isinstance(shared_budget, PrincipalConnectionBudget):
            raise ValueError("trusted shared principal budget required")
        self.shared_budget = shared_budget
        self.issue, self.factory, self.clock = issue, factory, clock
        self._slots = threading.BoundedSemaphore(max_connections)
        self._uncertain_closures: list[PhysicalCloseGuard] = []

    def _valid(
        self,
        capability: PrincipalCapability,
        binding: PrincipalBinding,
        *,
        not_before: datetime | None = None,
    ) -> datetime:
        if not isinstance(capability, PrincipalCapability) or capability.binding != binding:
            raise PrincipalUnavailableError("database credential scope mismatch")
        now = self.clock()
        times = (now, capability.issued_at, capability.expires_at)
        if any(not isinstance(t, datetime) or t.utcoffset() is None for t in times):
            raise PrincipalUnavailableError("database capability clock invalid")
        now = now.astimezone(UTC)
        issued_at = capability.issued_at.astimezone(UTC)
        expires_at = capability.expires_at.astimezone(UTC)
        if not_before is not None and now < not_before:
            raise PrincipalUnavailableError("database capability clock regressed")
        if not (
            issued_at <= now < expires_at
            and timedelta(0) < expires_at - issued_at <= timedelta(seconds=60)
        ):
            raise PrincipalUnavailableError("database capability expired or invalid")
        url = capability.url
        if not isinstance(url, URL) or (
            url.drivername != "postgresql+psycopg"
            or url.username != binding.login
            or url.database != binding.database
            or not url.password
            or not url.host
            or re.fullmatch(r"[a-zA-Z0-9_.:-]{1,253}", url.host) is None
            or (url.port is not None and not 1 <= url.port <= 65535)
            or url.query.get("sslmode") != "verify-full"
            or set(url.query) - {"sslmode", "sslrootcert", "sslcert", "sslkey"}
        ):
            raise PrincipalUnavailableError("database credential endpoint binding invalid")
        return now

    @contextmanager
    def open(self, binding: PrincipalBinding) -> Iterator[Session]:
        if not isinstance(binding, PrincipalBinding):
            raise PrincipalUnavailableError("trusted database principal binding required")
        try:
            with PROCESS_CONNECTION_CEILING.admit(binding.tenant_id) as process_lease:
                if self.shared_budget is None:
                    with self._open(binding, (process_lease,)) as session:
                        yield session
                else:
                    with (
                        self.shared_budget.admit(binding.tenant_id) as shared_lease,
                        self._open(binding, (process_lease, shared_lease)) as session,
                    ):
                        yield session
        except ConnectionBudgetExceededError as exc:
            raise PrincipalUnavailableError(str(exc)) from None

    @contextmanager
    def _open(
        self, binding: PrincipalBinding, leases: tuple[ConnectionBudgetLease, ...]
    ) -> Iterator[Session]:
        if not isinstance(binding, PrincipalBinding):
            raise PrincipalUnavailableError("trusted database principal binding required")
        if not self._slots.acquire(blocking=False):
            raise PrincipalUnavailableError("database principal connection budget exhausted")
        engine: Engine | None = None
        session: Session | None = None
        connection: Connection | None = None
        physical: object | None = None
        close_guard: PhysicalCloseGuard | None = None
        initiating_error: BaseException | None = None
        check_listener: Callable[[Connection], None] | None = None
        finish_listener: Callable[[Session, SessionTransaction, Connection], None] | None = None
        active = True
        refused = False
        try:
            # Secret issuance occurs outside the SQL transaction. No per-request broker
            # RPC under database row locks, no fallback universal role or tenant switching.
            capability = self.issue(binding)
            observed_at = self._valid(capability, binding)
            engine = self.factory(capability.url)
            close_guard = PhysicalCloseGuard(engine)

            def check(connection: Connection) -> None:
                nonlocal observed_at, refused
                if not active or refused:
                    raise PrincipalUnavailableError("database principal context closed or refused")
                try:
                    observed_at = self._valid(capability, binding, not_before=observed_at)
                    verify_principal(connection, binding)
                    # Any connection/row-lock wait can consume the capability lifetime.
                    observed_at = self._valid(capability, binding, not_before=observed_at)
                    current = session
                    if current is None or (
                        current.info.get("tenant_id") not in (None, binding.tenant_id)
                        or current.info.get("fixed_principal_binding") not in (None, binding)
                        or current.info.get("rls_bypass")
                    ):
                        raise PrincipalUnavailableError(
                            "database principal bookkeeping incompatible"
                        )
                    # Verified SQL identity first, derived compatibility bookkeeping second.
                    # No actor permission or authority is obtained from these mutable values.
                    current.info["tenant_id"] = binding.tenant_id
                    current.info["fixed_principal_binding"] = binding
                except BaseException:
                    # A caller catching a failed begin must not resurrect this scope by
                    # restoring a clock or retrying a different root transaction.
                    refused = True
                    raise

            check_listener = check
            event.listen(engine, "begin", check)
            # Own the checkout independently of Session cleanup. Engine.dispose cannot
            # close a connection that is still checked out by a failed Session.
            connection = engine.connect()
            physical = connection.connection.dbapi_connection
            if physical is None:
                raise PrincipalUnavailableError("physical database connection unavailable")
            close_guard.watch(physical)
            session = Session(connection, expire_on_commit=False, close_resets_only=False)

            def finish_begin(_: Session, __: SessionTransaction, ___: Connection) -> None:
                nonlocal observed_at, refused
                if __.nested:
                    return  # An admitted root retains its guard through business savepoints.
                if not active or refused:
                    raise PrincipalUnavailableError("database principal context closed or refused")
                try:
                    # Class-level callbacks (including legacy GUC bookkeeping) run before
                    # this instance listener and may themselves wait on SQL or scheduling.
                    observed_at = self._valid(capability, binding, not_before=observed_at)
                except BaseException:
                    refused = True
                    raise

            finish_listener = finish_begin
            event.listen(session, "after_begin", finish_begin)
            session.connection()  # Verify actual principal before exposing any SQL capability.
            yield session  # Caller owns commit/rollback; a committed ALLOW is not auth authority.
        except BaseException as exc:
            initiating_error = exc
            raise
        finally:
            active = False
            failed = False
            try:
                if engine is not None and check_listener is not None:
                    if event.contains(engine, "begin", check_listener):
                        event.remove(engine, "begin", check_listener)
                if session is not None and finish_listener is not None:
                    if event.contains(session, "after_begin", finish_listener):
                        event.remove(session, "after_begin", finish_listener)
            except BaseException:
                failed = True
            if session is not None:
                for operation in (session.rollback, session.close):
                    try:
                        operation()
                    except BaseException:
                        failed = True
            if connection is not None:
                if failed:
                    try:
                        connection.invalidate()
                    except BaseException:
                        failed = True
                try:
                    connection.close()
                except BaseException:
                    failed = True
                    # A failed normal close may still own a live DBAPI transaction/socket.
                    try:
                        connection.invalidate()
                    except BaseException:
                        failed = True
                    try:
                        connection.close()
                    except BaseException:
                        failed = True
            closed = connection is None
            if connection is not None:
                try:
                    closed = connection.closed and not connection.in_transaction()
                except BaseException:
                    failed = True
            if engine is not None:
                try:
                    engine.dispose()
                except BaseException:
                    failed = True
            if close_guard is not None:
                failed = failed or close_guard.had_failure
                if physical is not None:
                    closed = closed and close_guard.confirmed(physical)
                elif connection is not None or close_guard.unclosed_count:
                    closed = False
                if close_guard.unclosed_count:
                    closed = False
                if closed:
                    try:
                        close_guard.restore()
                    except BaseException:
                        failed = True
                else:
                    self._uncertain_closures.append(close_guard)
            if closed:
                self._slots.release()
            else:
                # All layers keep counting uncertain checkouts. Never admit more SQL just
                # because a finally block ran, and never release on a later request's say-so.
                for lease in leases:
                    lease.retain()
            if failed or not closed:
                if initiating_error is not None:
                    initiating_error.add_note(
                        "database principal cleanup failed; "
                        + ("owned connection closed" if closed else "capacity retained")
                    )
                else:
                    raise PrincipalCleanupError(connection_closed=closed) from None
