"""Audit P1-7: the knowledge read limiter's per-user table is bounded like core.ratelimit's."""

import pytest
from sbam_api.core.conventions import ApiError
from sbam_api.knowledge.graph import RateLimiter


def test_the_table_never_grows_past_the_cap() -> None:
    limiter = RateLimiter(rate=5, max_keys=10)
    for n in range(100):
        limiter.check(f"user-{n}", now=0.0)  # all inside one second: every one is live
    assert len(limiter._hits) == 10


def test_idle_users_are_dropped_first() -> None:
    limiter = RateLimiter(rate=5, max_keys=3)
    for n in range(3):
        limiter.check(f"old-{n}", now=0.0)
    limiter.check("new", now=5.0)  # the table is full: the three idle ones go
    assert set(limiter._hits) == {"new"}


def test_a_live_users_budget_still_counts_after_eviction_of_others() -> None:
    limiter = RateLimiter(rate=2, max_keys=2)
    limiter.check("busy", now=0.0)
    limiter.check("busy", now=0.1)
    limiter.check("other", now=0.2)
    with pytest.raises(ApiError):
        limiter.check("busy", now=0.3)  # still in the table, still limited


def test_the_default_cap_is_the_shared_one() -> None:
    from sbam_api.core.ratelimit import MAX_KEYS

    assert RateLimiter().max_keys == MAX_KEYS
