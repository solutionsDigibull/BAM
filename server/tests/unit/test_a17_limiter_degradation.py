"""A-17: the shared rate limiter's explicit, security-safe degradation when its database is gone."""

import pytest
from sbam_api.core.conventions import ApiError
from sbam_api.core.ratelimit import RateLimiter, RateLimiterUnavailableError, SharedBudget
from sqlalchemy.exc import OperationalError


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Broken:
    """A sessionmaker factory whose database is exhausted/unreachable."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> object:
        def make() -> object:
            self.calls += 1
            raise OperationalError("SELECT 1", {}, Exception("too many connections"))

        return make


def budget(broken: Broken, clock: Clock, replicas: int = 2, limit: int = 10) -> SharedBudget:
    return SharedBudget(limit, limit, broken, replicas=replicas, clock=clock)  # type: ignore[arg-type]


def test_a17_t01_a_privileged_caller_fails_closed_when_the_database_is_exhausted() -> None:
    shared = budget(Broken(), Clock())
    with pytest.raises(RateLimiterUnavailableError) as caught:
        shared.hit("w", "admin-1", privileged=True)
    assert caught.value.status == 503 and caught.value.headers == {"Retry-After": "5"}


def test_a17_t02_everyone_else_gets_a_degraded_share_of_the_cluster_limit() -> None:
    clock = Clock()
    shared = budget(Broken(), clock, replicas=2, limit=10)
    waits = [shared.hit("w", "fde-1") for _ in range(7)]
    assert waits[:5] == [0.0] * 5  # limit 10 / 2 replicas = 5 admitted by this process
    assert all(
        wait > 0 for wait in waits[5:]
    )  # the 6th is refused: 2 replicas stay near 10, not 20


def test_a17_t03_a_breaker_stops_asking_the_exhausted_database_and_closes_again() -> None:
    clock, broken = Clock(), Broken()
    shared = budget(broken, clock)
    for _ in range(3):
        shared.hit("w", "u")
    assert broken.calls == 3
    for _ in range(20):
        shared.hit("w", "u")
    assert broken.calls == 3  # breaker open: no further load on the database
    clock.now += SharedBudget.BREAKER_SECONDS + 1
    shared.hit("w", "u")
    assert broken.calls == 4  # one probe after the window


def test_a17_t04_the_request_path_refuses_a_privileged_write_with_503_not_a_silent_pass() -> None:
    limiter = RateLimiter(100, 100, shared=budget(Broken(), Clock()))
    limiter.check(
        "fde-1", "POST", "/api/v1/projects/x/notes", privileged=False
    )  # degraded, allowed
    with pytest.raises(ApiError) as caught:
        limiter.check("admin-1", "POST", "/api/v1/admin/users", privileged=True)
    assert caught.value.status == 503
    limiter.check("admin-1", "GET", "/api/v1/admin/users", privileged=True)  # reads are unlimited
