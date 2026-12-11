"""The per-actor scan budget (Phase C): the routes that feed clamd share one budget per user, apart from the general
write budget. Local sliding window here; the shared PostgreSQL bucket is proven in test_scan_budget_postgres.
"""

import pytest
from sbam_api.core.conventions import ApiError
from sbam_api.core.ratelimit import RateLimiter

PARSE = "/api/v1/admin/masters/parse"
IMPORT = "/api/v1/admin/masters/import"
ATTACH = "/api/v1/admin/master-documents"


def test_the_scan_routes_share_one_budget_per_actor() -> None:
    limiter = RateLimiter(1000, 1000, clock=lambda: 0.0, scan_per_minute=3)
    limiter.check("alice", "POST", PARSE)
    limiter.check("alice", "POST", IMPORT)
    limiter.check("alice", "POST", ATTACH)
    with pytest.raises(ApiError) as refused:
        limiter.check("alice", "POST", PARSE)
    assert refused.value.status == 429 and "Retry-After" in (refused.value.headers or {})
    limiter.check("bob", "POST", PARSE)  # another actor has their own budget


def test_other_routes_do_not_spend_the_scan_budget_and_reads_are_free() -> None:
    limiter = RateLimiter(1000, 1000, clock=lambda: 0.0, scan_per_minute=1)
    for _ in range(5):
        limiter.check("alice", "POST", "/api/v1/admin/projects")
        limiter.check("alice", "GET", PARSE)
    limiter.check("alice", "POST", PARSE)
    with pytest.raises(ApiError):
        limiter.check("alice", "POST", IMPORT)
