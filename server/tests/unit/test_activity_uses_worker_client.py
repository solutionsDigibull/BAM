"""Audit P1-7 round two: the two relays that call Temporal use the worker's own client
(`activity.client()`), not a new gRPC connection on every run."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from sbam_workers import mirror
from sbam_workers.ingest import start_waiting
from sbam_workers.sow import approval_relay
from temporalio.testing import ActivityEnvironment

NOW = datetime(2026, 12, 10, tzinfo=UTC)


def test_start_waiting_hands_the_worker_client_to_the_starter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker_client: Any = SimpleNamespace(name="worker")
    seen: list[Any] = []

    async def starter(client: Any, sessions: Any, before: datetime) -> tuple[int, int]:
        seen.append(client)
        return 2, 1

    monkeypatch.setattr(mirror, "sessions", lambda: lambda: _Session())
    monkeypatch.setattr(start_waiting, "waiting_for_ingestion", lambda *a: [("t", "p", "v")])
    monkeypatch.setattr(start_waiting, "start_stale_waiting", starter)
    env = ActivityEnvironment(client=worker_client)
    result = asyncio.run(env.run(start_waiting.start_waiting_ingestions, NOW))
    assert seen == [worker_client]
    assert (result.started, result.failed) == (2, 1)


def test_start_waiting_without_work_never_touches_the_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mirror, "sessions", lambda: lambda: _Session())
    monkeypatch.setattr(start_waiting, "waiting_for_ingestion", lambda *a: [])
    result = asyncio.run(ActivityEnvironment().run(start_waiting.start_waiting_ingestions, NOW))
    assert (result.started, result.failed) == (0, 0)  # no client was available, none was needed


def test_approval_relay_hands_the_worker_client_to_redelivery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker_client: Any = SimpleNamespace(name="worker")
    seen: list[Any] = []

    async def redeliver(sessions: Any, get_client: Any, now: datetime) -> tuple[int, int]:
        seen.extend([await get_client(), await get_client()])
        return 3, 0

    monkeypatch.setattr(mirror, "sessions", lambda: lambda: _Session())
    monkeypatch.setattr(approval_relay, "redeliver_pending", redeliver)
    env = ActivityEnvironment(client=worker_client)
    result = asyncio.run(env.run(approval_relay.relay_sow_approvals, NOW))
    assert seen == [worker_client, worker_client]
    assert (result.sent, result.failed) == (3, 0)


class _Session:
    def __enter__(self) -> "_Session":
        return self

    def __exit__(self, *exc: object) -> None:
        return None
