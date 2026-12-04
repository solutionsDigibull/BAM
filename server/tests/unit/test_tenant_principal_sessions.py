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
