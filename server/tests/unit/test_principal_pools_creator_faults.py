"""Creator post-connect faults (no PostgreSQL): a socket that exists is never forgotten."""

import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sbam_api.tenancy.connection_budget import PrincipalConnectionBudget
from sbam_api.tenancy.principal_pools import PoolConfig, PrincipalPoolManager, StaticDirectory
from sbam_api.tenancy.principal_sessions import (
    PrincipalBinding,
    PrincipalCapability,
    PrincipalPurpose,
    PrincipalUnavailableError,
)
from sqlalchemy import URL

T = uuid.UUID(int=9)
BINDING = PrincipalBinding(T, "creator_login", "bam", 1, PrincipalPurpose.READ)


@pytest.fixture(autouse=True)
def process_budget(monkeypatch: pytest.MonkeyPatch) -> PrincipalConnectionBudget:
    # An uncertain socket permanently poisons its admission by design. Isolate only
    # this synthetic test process allocation; never reset a real provider's budget.
    budget = PrincipalConnectionBudget(limit=2, per_tenant_limit=2)
    monkeypatch.setattr("sbam_api.tenancy.principal_pools.PROCESS_CONNECTION_CEILING", budget)
    return budget


class Handle(sqlite3.Connection):
    refuse_configuration = False
    refuse_close = False

    @property
    def prepare_threshold(self) -> None:
        return None

    @prepare_threshold.setter
    def prepare_threshold(self, value: object) -> None:
        if self.refuse_configuration:
            raise OSError("post-connect configuration failed")

    def close(self) -> None:
        if self.refuse_close:
            raise OSError("driver close failed")
        super().close()


def manager(handles: list[Handle], **flags: bool) -> tuple[PrincipalPoolManager, Any]:
    budget = PrincipalConnectionBudget(limit=2, per_tenant_limit=2)

    def issue(binding: PrincipalBinding) -> PrincipalCapability:
        now = datetime.now(UTC)
        url = URL.create(
            "postgresql+psycopg",
            binding.login,
            "x",
            "db.invalid",
            5432,
            binding.database,
            {"sslmode": "verify-full"},
        )
        return PrincipalCapability(
            binding, url, now - timedelta(seconds=1), now + timedelta(seconds=30)
        )

    def connect(_: PrincipalCapability) -> Handle:
        handle = Handle(":memory:", check_same_thread=False)
        for name, value in flags.items():
            setattr(handle, name, value)
        handles.append(handle)
        return handle

    pool_manager = PrincipalPoolManager(
        directory=StaticDirectory(lambda: frozenset({BINDING})),
        issue=issue,
        shared_budget=budget,
        config=PoolConfig(),
        connect=connect,
    )
    return pool_manager, budget


def test_creator_t01_configuration_failure_closes_socket_then_releases() -> None:
    handles: list[Handle] = []
    pools, budget = manager(handles, refuse_configuration=True)
    pool = pools._make(BINDING)
    with pytest.raises(PrincipalUnavailableError):
        pools._dial(pool)
    assert handles[0].refuse_close is False
    with pytest.raises(sqlite3.ProgrammingError):
        handles[0].execute("SELECT 1")  # the created socket was really closed
    assert budget.snapshot().active == 0 and not pool.sockets and not pool.uncertain


def test_creator_t02_unverifiable_close_retains_admission_and_the_handle(
    process_budget: PrincipalConnectionBudget,
) -> None:
    handles: list[Handle] = []
    pools, budget = manager(handles, refuse_configuration=True, refuse_close=True)
    pool = pools._make(BINDING)
    with pytest.raises(PrincipalUnavailableError):
        pools._dial(pool)
    assert handles[0].execute("SELECT 1").fetchone() == (1,)  # the unknown socket is still alive
    assert budget.snapshot().active == 1  # admission stays counted, never freed on a guess
    assert len(pool.uncertain) == 1 and pool.guard is not None and pool.guard.unclosed_count == 1
    handles[0].refuse_close = False
    handles[0].close()  # the test, not the pool, finally closes it
    # Manual test cleanup does not manufacture a verified provider receipt or reset
    # terminally retained admission. The fixture allocation is discarded after test.
    assert process_budget.snapshot().active == budget.snapshot().active == 1
