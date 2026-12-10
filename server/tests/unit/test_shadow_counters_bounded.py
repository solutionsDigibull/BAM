"""Audit P1-7: the shadow probe's per-(tenant, purpose) timestamps are bounded."""

import uuid
from types import SimpleNamespace

import pytest
from sbam_api.db import routing
from sbam_api.db.routing import ShadowCounters
from sbam_api.tenancy.principal_sessions import PrincipalPurpose

READ = PrincipalPurpose.READ


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(routing, "time", SimpleNamespace(monotonic=fake))  # not the real module
    return fake


def test_the_interval_behaviour_is_unchanged(clock: Clock) -> None:
    counters, tenant = ShadowCounters(), uuid.uuid4()
    assert counters.due(tenant, READ, 30.0) is True
    clock.now += 29.9
    assert counters.due(tenant, READ, 30.0) is False
    assert counters.skipped == 1
    clock.now += 0.2
    assert counters.due(tenant, READ, 30.0) is True


def test_the_map_never_grows_past_the_cap(clock: Clock) -> None:
    counters = ShadowCounters(max_keys=8)
    for _ in range(100):
        clock.now += 1
        assert counters.due(uuid.uuid4(), READ, 30.0) is True
        assert len(counters._last) <= 8


def test_the_oldest_key_is_evicted_first(clock: Clock) -> None:
    counters = ShadowCounters(max_keys=3)
    first, second, third, fourth = (uuid.uuid4() for _ in range(4))
    for tenant in (first, second, third):
        clock.now += 1
        counters.due(tenant, READ, 30.0)
    clock.now += 1
    counters.due(fourth, READ, 30.0)  # evicts `first`
    assert (first, READ) not in counters._last
    assert {second, third, fourth} == {t for t, _ in counters._last}
    # a tenant still inside its interval keeps being skipped
    assert counters.due(fourth, READ, 30.0) is False
    # an evicted tenant is merely probed early, never refused
    assert counters.due(first, READ, 30.0) is True


def test_a_refreshed_key_moves_to_the_young_end(clock: Clock) -> None:
    counters = ShadowCounters(max_keys=2)
    a, b, c = (uuid.uuid4() for _ in range(3))
    counters.due(a, READ, 10.0)
    clock.now += 1
    counters.due(b, READ, 10.0)
    clock.now += 20
    counters.due(a, READ, 10.0)  # due again: a is now the youngest
    clock.now += 1
    counters.due(c, READ, 10.0)  # evicts b, the oldest
    assert {t for t, _ in counters._last} == {a, c}


def test_the_default_cap_is_positive_and_a_zero_cap_is_clamped() -> None:
    assert routing.MAX_SHADOW_KEYS >= 1024
    counters = ShadowCounters(max_keys=0)
    assert counters.due(uuid.uuid4(), READ, 1.0) is True
    assert len(counters._last) == 1
