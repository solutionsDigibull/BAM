"""Fixed-login validation and capability lifecycle; no live services."""

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from sbam_api.tenancy.principal_sessions import (
    PrincipalBinding,
    PrincipalCapability,
    PrincipalPurpose,
    PrincipalSessions,
    PrincipalUnavailableError,
    verify_principal,
)
from sqlalchemy import URL

TENANT = uuid.UUID(int=1)
BINDING = PrincipalBinding(TENANT, "tenant_a", "shared", 1)
NOW = datetime(2026, 12, 4, tzinfo=UTC)
URL_A = URL.create(
    "postgresql+psycopg",
    username="tenant_a",
    password="synthetic",  # noqa: S106 - synthetic value, no service credential
    host="db.invalid",
    database="shared",
    query={"sslmode": "verify-full"},
)
CAP = PrincipalCapability(BINDING, URL_A, NOW, NOW + timedelta(seconds=30))


def service() -> PrincipalSessions:
    return PrincipalSessions(issue=lambda _: CAP, max_connections=1, clock=lambda: NOW)


def row() -> dict[str, Any]:
    return {
        "login": "tenant_a",
        "execution_role": "tenant_a",
        "database": "shared",
        "rolsuper": False,
        "rolbypassrls": False,
        "rolcreaterole": False,
        "rolcreatedb": False,
        "rolreplication": False,
        "rolcanlogin": True,
        "membership": False,
        "owns_relations": False,
        "owns_schema": False,
        "owns_routines": False,
        "owns_database": False,
        "tenant_id": TENANT,
        "credential_generation": 1,
        "purpose": "read",
    }


def connection(rows: list[dict[str, Any]]) -> Any:
    conn = MagicMock()
    conn.dialect = SimpleNamespace(name="postgresql")
    conn.exec_driver_sql.return_value.mappings.return_value.all.return_value = rows
    return conn


def test_principal_t01_actual_binding_has_no_context_switch_sql() -> None:
    conn = connection([row()])
    verify_principal(conn, BINDING)
    sql = conn.exec_driver_sql.call_args.args[0]
    assert "session_user" in sql and "bam_guard.tenant_binding()" in sql
    assert "SET ROLE" not in sql and "set_config" not in sql


@pytest.mark.parametrize(
    "change",
    [
        {"login": "tenant_b"},
        {"execution_role": "owner"},
        {"database": "other"},
        {"tenant_id": uuid.UUID(int=2)},
        {"credential_generation": 2},
        {"purpose": "command"},
        {"rolcanlogin": False},
        *[
            {key: True}
            for key in (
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
        ],
    ],
)
def test_principal_t02_wrong_binding_or_unsafe_role_refuses(change: dict[str, Any]) -> None:
    with pytest.raises(PrincipalUnavailableError):
        verify_principal(connection([{**row(), **change}]), BINDING)


@pytest.mark.parametrize("count", [0, 2])
def test_principal_t03_missing_or_ambiguous_mapping_refuses(count: int) -> None:
    with pytest.raises(PrincipalUnavailableError, match="missing or ambiguous"):
        verify_principal(connection([row()] * count), BINDING)


@pytest.mark.parametrize(
    "url",
    [
        URL_A.set(username="tenant_b"),
        URL_A.set(database="other"),
        URL_A.set(password=""),
        URL_A.update_query_dict({"sslmode": "require"}),
        URL_A.update_query_dict({"options": "-c role=owner"}),
        URL_A.update_query_dict({"host": "other.invalid"}),
        URL_A.set(host="/tmp/socket"),  # noqa: S108 - rejected URL, no file I/O
    ],
)
def test_principal_t04_endpoint_binding_rejects_overrides(url: URL) -> None:
    with pytest.raises(PrincipalUnavailableError, match="endpoint"):
        service()._valid(replace(CAP, url=url), BINDING)


@pytest.mark.parametrize(
    "change",
    [
        {"expires_at": NOW},
        {"issued_at": NOW + timedelta(seconds=1)},
        {"expires_at": NOW + timedelta(seconds=61)},
        {"issued_at": NOW.replace(tzinfo=None)},
        {"binding": replace(BINDING, credential_generation=2)},
    ],
)
def test_principal_t05_expired_naive_or_wrong_generation_refuses(change: dict[str, Any]) -> None:
    with pytest.raises(PrincipalUnavailableError):
        service()._valid(replace(CAP, **change), BINDING)


def test_principal_t06_issue_failure_releases_admission_budget() -> None:
    calls = 0

    def issue(_: PrincipalBinding) -> PrincipalCapability:
        nonlocal calls
        calls += 1
        raise PrincipalUnavailableError("synthetic issuance failure")

    svc = PrincipalSessions(issue=issue, max_connections=1, clock=lambda: NOW)
    for _ in range(2):
        with pytest.raises(PrincipalUnavailableError, match="issuance"):
            with svc.open(BINDING):
                pytest.fail("must not yield")
    assert calls == 2


@pytest.mark.parametrize("size", [0, 33, True])
def test_principal_t07_connection_allocation_is_bounded(size: int) -> None:
    with pytest.raises(ValueError):
        PrincipalSessions(issue=lambda _: CAP, max_connections=size)


def test_principal_t08_no_secret_in_capability_repr() -> None:
    assert "synthetic" not in repr(CAP) and "db.invalid" not in repr(CAP)


def test_principal_t09_purpose_is_immutable_and_not_actor_authority() -> None:
    command = replace(BINDING, purpose=PrincipalPurpose.COMMAND)
    assert command != BINDING
    with pytest.raises(PrincipalUnavailableError):
        service()._valid(CAP, command)


@pytest.mark.parametrize("next_transaction", [False, True])
def test_principal_t10_postwait_expiry_never_exposes_or_reopens_session(
    monkeypatch: pytest.MonkeyPatch, next_transaction: bool
) -> None:
    from sbam_api.db.session import make_engine

    clock = [NOW]
    delay = [not next_transaction]

    def verify(*_: object) -> None:
        if delay[0]:
            clock[0] = CAP.expires_at

    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.verify_principal", verify)
    svc = PrincipalSessions(
        issue=lambda _: CAP,
        max_connections=1,
        clock=lambda: clock[0],
        factory=lambda _: make_engine("sqlite://"),
    )
    if next_transaction:
        with svc.open(BINDING) as session:
            session.commit()
            delay[0] = True
            with pytest.raises(PrincipalUnavailableError, match="expired"):
                session.connection()
    else:
        with pytest.raises(PrincipalUnavailableError, match="expired"):
            with svc.open(BINDING):
                pytest.fail("expired capability was exposed after the verification wait")


def test_principal_t11_clock_regression_during_verification_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sbam_api.db.session import make_engine

    clock = [NOW + timedelta(seconds=10)]

    def verify(*_: object) -> None:
        clock[0] -= timedelta(seconds=1)

    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.verify_principal", verify)
    svc = PrincipalSessions(
        issue=lambda _: CAP,
        max_connections=1,
        clock=lambda: clock[0],
        factory=lambda _: make_engine("sqlite://"),
    )
    with pytest.raises(PrincipalUnavailableError, match="regressed"):
        with svc.open(BINDING):
            pytest.fail("backward clock must not extend a capability")


def test_principal_t12_clock_regression_between_roots_refuses_before_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sbam_api.db.session import make_engine

    clock = [NOW + timedelta(seconds=10)]
    calls = [0]

    def verify(*_: object) -> None:
        calls[0] += 1

    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.verify_principal", verify)
    svc = PrincipalSessions(
        issue=lambda _: CAP,
        max_connections=1,
        clock=lambda: clock[0],
        factory=lambda _: make_engine("sqlite://"),
    )
    with svc.open(BINDING) as session:
        session.commit()
        clock[0] -= timedelta(seconds=1)
        with pytest.raises(PrincipalUnavailableError, match="regressed"):
            session.connection()
    assert calls == [1]


def test_principal_t13_refused_root_cannot_be_resurrected_with_restored_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sbam_api.db.session import make_engine

    clock = [NOW + timedelta(seconds=10)]
    regress = [False]

    def verify(*_: object) -> None:
        if regress[0]:
            clock[0] -= timedelta(seconds=1)

    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.verify_principal", verify)
    svc = PrincipalSessions(
        issue=lambda _: CAP,
        max_connections=1,
        clock=lambda: clock[0],
        factory=lambda _: make_engine("sqlite://"),
    )
    with svc.open(BINDING) as session:
        session.commit()
        regress[0] = True
        with pytest.raises(PrincipalUnavailableError, match="regressed"):
            session.connection()
        session.rollback()
        regress[0] = False
        clock[0] = NOW + timedelta(seconds=10)
        with pytest.raises(PrincipalUnavailableError, match="refused"):
            session.connection()


def test_principal_t14_late_session_begin_callback_cannot_expose_expired_capability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sbam_api.db.session import make_engine
    from sqlalchemy import Connection, event
    from sqlalchemy.orm import Session, SessionTransaction

    clock = [NOW]
    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.verify_principal", lambda *_: None)

    def late(_: Session, __: SessionTransaction, ___: Connection) -> None:
        clock[0] = CAP.expires_at

    event.listen(Session, "after_begin", late)
    try:
        svc = PrincipalSessions(
            issue=lambda _: CAP,
            max_connections=1,
            clock=lambda: clock[0],
            factory=lambda _: make_engine("sqlite://"),
        )
        with pytest.raises(PrincipalUnavailableError, match="expired"):
            with svc.open(BINDING):
                pytest.fail("later begin callbacks consumed the capability lifetime")
    finally:
        event.remove(Session, "after_begin", late)


def test_principal_t15_verified_bookkeeping_is_exact_and_rebinding_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sbam_api.db.session import make_engine

    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.verify_principal", lambda *_: None)
    svc = PrincipalSessions(
        issue=lambda _: CAP,
        max_connections=1,
        clock=lambda: NOW,
        factory=lambda _: make_engine("sqlite://"),
    )
    with svc.open(BINDING) as session:
        assert session.info["tenant_id"] == TENANT
        assert session.info["fixed_principal_binding"] == BINDING
        assert not session.info.get("rls_bypass")
        session.commit()
        session.info["tenant_id"] = uuid.UUID(int=2)
        with pytest.raises(PrincipalUnavailableError, match="bookkeeping"):
            session.connection()
