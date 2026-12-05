"""Receipt/root binding semantics without PostgreSQL (the SQL body has its own PG run)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from sbam_api.tenancy import credential_receipt as cr
from sbam_api.tenancy.principal_sessions import (
    PrincipalBinding,
    PrincipalPurpose,
    PrincipalUnavailableError,
)

BINDING = PrincipalBinding(UUID(int=5), "c0_login", "bam", 3, PrincipalPurpose.COMMAND)


CTX = SimpleNamespace(tenant_id=str(BINDING.tenant_id))


class Root:
    nested = False


class Conn:
    closed = False

    def __init__(self, pid: int = 4242) -> None:
        self.dbapi = SimpleNamespace(info=SimpleNamespace(backend_pid=pid))
        self.connection = SimpleNamespace(dbapi_connection=self.dbapi)
        self.root = Root()
        self.active = True

    def get_transaction(self) -> Any:
        return self.root

    def in_transaction(self) -> bool:
        return self.active

    def in_nested_transaction(self) -> bool:
        return False


class FakeSession:
    def __init__(self) -> None:
        self.root, self.conn = Root(), Conn()
        self.in_progress, self.is_active, self.nested_now = True, True, False

    def in_nested_transaction(self) -> bool:
        return self.nested_now

    def get_transaction(self) -> Any:
        return self.root

    def in_transaction(self) -> bool:
        return self.in_progress

    def connection(self) -> Conn:
        return self.conn


def install(session: FakeSession, until: datetime | None = None) -> cr.CredentialReceipt:
    receipt = cr.CredentialReceipt(
        BINDING, 7, 4242, "100", datetime.now(UTC), until or datetime.now(UTC) + timedelta(hours=1)
    )
    cr._HELD[session.root] = cr._Held(  # type: ignore[index]
        receipt,
        session.conn,
        session.conn.root,
        session.conn.dbapi,
        __import__("weakref").ref(session.root),
    )
    return receipt


def test_receipt_t01_held_on_the_same_root_connection_and_backend_is_accepted() -> None:
    session = FakeSession()
    receipt = install(session)
    assert cr.current_receipt(session, CTX) is receipt  # type: ignore[arg-type]
    cr.assert_credential_held(session, CTX)  # type: ignore[arg-type]  # returns nothing


def test_receipt_t02_a_new_root_a_reconnect_or_another_session_has_no_receipt() -> None:
    session = FakeSession()
    install(session)
    session.root = Root()  # the previous root ended; a new transaction began
    with pytest.raises(PrincipalUnavailableError):
        cr.assert_credential_held(session, CTX)  # type: ignore[arg-type]
    other = FakeSession()
    with pytest.raises(PrincipalUnavailableError):
        cr.assert_credential_held(other, CTX)  # type: ignore[arg-type]
    session = FakeSession()
    install(session)
    session.conn = Conn()  # a reconnect: different connection object and driver handle
    with pytest.raises(PrincipalUnavailableError):
        cr.assert_credential_held(session, CTX)  # type: ignore[arg-type]


def test_receipt_t03_backend_change_closed_connection_inactive_and_expiry_fail_closed() -> None:
    session = FakeSession()
    install(session)
    session.conn.dbapi.info.backend_pid = 9999  # the backend behind the root changed
    with pytest.raises(PrincipalUnavailableError):
        cr.assert_credential_held(session, CTX)  # type: ignore[arg-type]
    for mutate in ("closed", "inactive", "no_transaction"):
        session = FakeSession()
        install(session)
        if mutate == "closed":
            session.conn.closed = True
        elif mutate == "inactive":
            session.is_active = False
        else:
            session.in_progress = False
        with pytest.raises(PrincipalUnavailableError):
            cr.assert_credential_held(session, CTX)  # type: ignore[arg-type]
    session = FakeSession()
    install(session, datetime.now(UTC) - timedelta(seconds=1))
    with pytest.raises(PrincipalUnavailableError):
        cr.assert_credential_held(session, CTX)  # type: ignore[arg-type]


def test_receipt_t04_acquire_refuses_a_nested_or_inactive_root_and_never_reruns() -> None:
    session = FakeSession()
    session.root.nested = True
    with pytest.raises(PrincipalUnavailableError):
        cr.acquire_credential_receipt(session, BINDING)  # type: ignore[arg-type]
    session = FakeSession()
    session.in_progress = False
    with pytest.raises(PrincipalUnavailableError):
        cr.acquire_credential_receipt(session, BINDING)  # type: ignore[arg-type]
    session = FakeSession()
    install(session)
    with pytest.raises(PrincipalUnavailableError):  # one verification per root
        cr.acquire_credential_receipt(session, BINDING)  # type: ignore[arg-type]


def test_receipt_t05_context_must_name_the_receipts_tenant_and_connection_root_is_pinned() -> None:
    session = FakeSession()
    install(session)
    for bad in (None, SimpleNamespace(), SimpleNamespace(tenant_id=str(UUID(int=6)))):
        with pytest.raises(PrincipalUnavailableError):
            cr.assert_credential_held(session, bad)  # type: ignore[arg-type]
    session.conn.root = Root()  # a low-level Connection commit()+begin(): same DBAPI/PID, new root
    with pytest.raises(PrincipalUnavailableError):
        cr.assert_credential_held(session, CTX)  # type: ignore[arg-type]


def test_receipt_t06_acquire_inside_a_savepoint_is_refused() -> None:
    session = FakeSession()
    session.nested_now = True
    with pytest.raises(PrincipalUnavailableError):
        cr.acquire_credential_receipt(session, BINDING)  # type: ignore[arg-type]
