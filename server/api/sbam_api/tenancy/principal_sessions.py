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
    PrincipalConnectionBudget,
)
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


# No tenant/context GUC or SET ROLE is used. The protected helper reads immutable
# authenticated session_user + role OID mapping and returns zero rows for retired scope.
_CHECK = """SELECT session_user AS login,current_user AS execution_role,
 current_database() AS database,r.rolsuper,r.rolbypassrls,r.rolcreaterole,
 r.rolcreatedb,r.rolreplication,r.rolcanlogin,
 EXISTS(SELECT 1 FROM pg_catalog.pg_auth_members WHERE member=r.oid) AS membership,
 EXISTS(SELECT 1 FROM pg_catalog.pg_class WHERE relowner=r.oid) AS owns_relations,
 EXISTS(SELECT 1 FROM pg_catalog.pg_namespace WHERE nspowner=r.oid) AS owns_schema,
 EXISTS(SELECT 1 FROM pg_catalog.pg_proc WHERE proowner=r.oid) AS owns_routines,
 EXISTS(SELECT 1 FROM pg_catalog.pg_database WHERE datdba=r.oid) AS owns_database,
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
            with PROCESS_CONNECTION_CEILING.admit(binding.tenant_id):
                if self.shared_budget is None:
                    with self._open(binding) as session:
                        yield session
                else:
                    with (
                        self.shared_budget.admit(binding.tenant_id),
                        self._open(binding) as session,
                    ):
                        yield session
        except ConnectionBudgetExceededError as exc:
            raise PrincipalUnavailableError(str(exc)) from None

    @contextmanager
    def _open(self, binding: PrincipalBinding) -> Iterator[Session]:
        if not isinstance(binding, PrincipalBinding):
            raise PrincipalUnavailableError("trusted database principal binding required")
        if not self._slots.acquire(blocking=False):
            raise PrincipalUnavailableError("database principal connection budget exhausted")
        engine: Engine | None = None
        session: Session | None = None
        active = True
        refused = False
        try:
            # Secret issuance occurs outside the SQL transaction. No per-request broker
            # RPC under database row locks, no fallback universal role or tenant switching.
            capability = self.issue(binding)
            observed_at = self._valid(capability, binding)
            engine = self.factory(capability.url)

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

            event.listen(engine, "begin", check)
            session = Session(engine, expire_on_commit=False, close_resets_only=False)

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

            event.listen(session, "after_begin", finish_begin)
            session.connection()  # Verify actual principal before exposing any SQL capability.
            yield session  # Caller owns commit/rollback; a committed ALLOW is not auth authority.
        except PrincipalUnavailableError:
            raise
        finally:
            active = False
            try:
                if session is not None:
                    try:
                        session.rollback()
                    finally:
                        session.close()
            finally:
                try:
                    if engine is not None:
                        engine.dispose()
                finally:
                    self._slots.release()
