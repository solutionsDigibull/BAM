"""Audit P1-7: the eval gate closes the HTTP clients its live factories open."""

import asyncio

import httpx
import pytest
from sbam_workers.evals import gate


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEMPORAL_HOST", "temporal:7233")  # `_live_client` reads WorkerSettings


def test_live_clients_are_closed_after_the_gate_runs(env: None) -> None:
    opened: list[httpx.AsyncClient] = []

    async def run() -> str:
        gate._live_client(None)  # as every live factory does
        gate._live_client(None)
        opened.extend(gate._live_http)
        assert not any(c.is_closed for c in opened)  # still usable while the gate runs
        return "report"

    assert asyncio.run(gate._closing(run())) == "report"
    assert len(opened) == 2 and all(c.is_closed for c in opened)
    assert gate._live_http == []


def test_they_are_closed_when_the_gate_fails(env: None) -> None:
    opened: list[httpx.AsyncClient] = []

    async def run() -> str:
        gate._live_client(None)
        opened.extend(gate._live_http)
        raise RuntimeError("model unreachable")

    with pytest.raises(RuntimeError):
        asyncio.run(gate._closing(run()))
    assert opened[0].is_closed and gate._live_http == []
