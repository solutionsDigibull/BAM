"""`commit_register` reuses one Bifrost HTTP client for the worker process.

Each register used to build a `HttpBifrostRegistry` (so a new `httpx.Client` and connection pool)
that nothing ever closed; a long-lived worker leaked one per Commit.
"""

from collections.abc import Iterator
from typing import Any, ClassVar

import httpx
import pytest
from sbam_api.workflow_registry.bifrost import HttpBifrostRegistry, RegistryUnavailable
from sbam_workers import mirror
from sbam_workers.commit import activities
from sbam_workers.settings import WorkerSettings

TOKEN = "setup-token-0123456789"  # noqa: S105 - a test value


class CountingClient(httpx.Client):
    made: ClassVar[list["CountingClient"]] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        CountingClient.made.append(self)


@pytest.fixture
def counted(monkeypatch: pytest.MonkeyPatch) -> list[CountingClient]:
    CountingClient.made = []
    monkeypatch.setattr(httpx, "Client", CountingClient)
    return CountingClient.made


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch) -> Iterator[activities.CommitSteps]:
    """The real `_steps()` wiring, with the parts that need a database or a host stubbed."""
    monkeypatch.setenv("TEMPORAL_HOST", "temporal:7233")
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("BIFROST_URL", "http://bifrost.invalid:8080")
    monkeypatch.setenv("BIFROST_SETUP_TOKEN", TOKEN)
    monkeypatch.setattr(activities, "make_backend", lambda settings: object())
    monkeypatch.setattr(activities, "make_runtime", lambda *args: object())
    monkeypatch.setattr(mirror, "sessions", lambda: object())
    activities._steps.cache_clear()
    try:
        yield activities._steps()
    finally:
        activities._steps.cache_clear()


def test_every_register_shares_one_client(
    steps: activities.CommitSteps, counted: list[CountingClient]
) -> None:
    registries = [steps.bifrost() for _ in range(3)]
    assert all(r is registries[0] for r in registries)
    assert isinstance(registries[0], HttpBifrostRegistry)
    assert len(counted) == 1  # the old code built (and leaked) one per call
    assert not counted[0].is_closed


def test_no_token_raises_each_time_and_builds_no_client(
    monkeypatch: pytest.MonkeyPatch, counted: list[CountingClient]
) -> None:
    monkeypatch.setenv("TEMPORAL_HOST", "temporal:7233")
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.delenv("BIFROST_SETUP_TOKEN", raising=False)
    settings = WorkerSettings(_env_file=None)  # type: ignore[call-arg]
    get = activities.shared_registry(settings)
    for _ in range(2):  # not cached: the retry after the operator sets a token must still work
        with pytest.raises(RegistryUnavailable):
            get()
    assert counted == []
