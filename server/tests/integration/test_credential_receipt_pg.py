"""Pooled C0 receipt on a real restricted LOGIN, root, backend and registry (owned fixture only)."""

from types import SimpleNamespace
from typing import Any

import pytest
from sbam_api.tenancy import credential_receipt as cr
from sbam_api.tenancy.principal_sessions import PrincipalUnavailableError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from .test_auth_command_credential_pg import (  # noqa: F401
    TENANT,
    _stack_up,
    credential_world,
)

pytestmark = pytest.mark.integration
CTX = SimpleNamespace(tenant_id=str(TENANT))


def _session(world: dict[str, Any], name: str) -> Session:
    engine = create_engine(world["url"].set(username=name), poolclass=NullPool)
    session = Session(engine)
    session.info["engine"] = engine  # keep it alive for the test
    return session


def _close(session: Session) -> None:
    session.rollback()
    session.close()
    session.info["engine"].dispose()


def test_receipt_pg01_exact_trusted_login_receipt_is_held_on_its_root_only(
    credential_world: dict[str, Any],  # noqa: F811
) -> None:
    w = credential_world
    session = _session(w, w["names"][0])
    try:
        session.execute(text("SELECT 1"))  # the root is open (the pooled Session is already active)
        receipt = cr.acquire_credential_receipt(session, w["bindings"][0])
        assert receipt.binding.tenant_id == TENANT and receipt.role_oid == w["oids"][w["names"][0]]
        assert cr.current_receipt(session, CTX) is receipt  # local, no SQL
        cr.assert_credential_held(session, CTX)  # returns nothing
        session.commit()  # the root ends: the receipt dies with it
        session.execute(text("SELECT 1"))  # a NEW root
        with pytest.raises(PrincipalUnavailableError):
            cr.assert_credential_held(session, CTX)
        again = cr.acquire_credential_receipt(session, w["bindings"][0])  # re-verified, not reused
        assert again.transaction_id != receipt.transaction_id
    finally:
        _close(session)


def test_receipt_pg02_no_execute_wrong_binding_and_wrong_purpose_all_fail_closed_redacted(
    credential_world: dict[str, Any],  # noqa: F811
) -> None:
    w = credential_world
    for index in (1, 2):  # generic COMMAND and READ: no EXECUTE on the function
        session = _session(w, w["names"][index])
        try:
            session.execute(text("SELECT 1"))
            with pytest.raises(PrincipalUnavailableError) as caught:
                cr.acquire_credential_receipt(session, w["bindings"][index])
            assert "bam_auth" not in str(caught.value) and "permission" not in str(caught.value)
        finally:
            _close(session)
    session = _session(w, w["names"][0])
    try:
        session.execute(text("SELECT 1"))
        wrong = type(w["bindings"][0])(
            TENANT, w["names"][0], w["bindings"][0].database, 99, w["bindings"][0].purpose
        )
        with pytest.raises(PrincipalUnavailableError):
            cr.acquire_credential_receipt(session, wrong)
    finally:
        _close(session)


def test_receipt_pg03_a_different_session_or_reconnect_has_no_receipt(
    credential_world: dict[str, Any],  # noqa: F811
) -> None:
    w = credential_world
    first, second = _session(w, w["names"][0]), _session(w, w["names"][0])
    try:
        first.execute(text("SELECT 1"))
        second.execute(text("SELECT 1"))
        cr.acquire_credential_receipt(first, w["bindings"][0])
        with pytest.raises(PrincipalUnavailableError):
            cr.assert_credential_held(second, CTX)  # another Session/connection/backend
    finally:
        _close(first)
        _close(second)


def test_receipt_pg04_savepoint_acquisition_and_low_level_commit_cannot_hold_a_receipt(
    credential_world: dict[str, Any],  # noqa: F811
) -> None:
    w = credential_world
    session = _session(w, w["names"][0])
    try:
        session.execute(text("SELECT 1"))
        nested = session.begin_nested()  # C0 inside a child would die with the child's ROLLBACK
        with pytest.raises(PrincipalUnavailableError):
            cr.acquire_credential_receipt(session, w["bindings"][0])
        nested.rollback()
        with pytest.raises(PrincipalUnavailableError):
            cr.assert_credential_held(session, CTX)  # nothing is held after the child rolled back
        cr.acquire_credential_receipt(session, w["bindings"][0])
        cr.assert_credential_held(session, CTX)
        connection = session.connection()
        connection.commit()  # low-level commit: the guard is gone, Session/DBAPI/PID unchanged
        connection.begin()
        with pytest.raises(PrincipalUnavailableError):
            cr.assert_credential_held(session, CTX)
        with pytest.raises(PrincipalUnavailableError):  # and the wrong tenant is refused up front
            cr.assert_credential_held(
                session, SimpleNamespace(tenant_id="00000000-0000-0000-0000-0000000000ff")
            )
    finally:
        _close(session)
