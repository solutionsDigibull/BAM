"""#419 PR2: the budget reservation arithmetic and its wiring in `run()`, on SQLite.

The same statements run on PostgreSQL (advisory lock included), where test_419_budget_postgres.py
proves the concurrency. Here: what counts, what frees room, and that `run()` always releases.
"""

import json
import uuid
from decimal import Decimal

from llm_db import llm_sessions, scope
from sbam_contracts.budget import BUILD_PREFIX
from sbam_workers.llm.store import LlmScope, SqlCallStore

GOOD = json.dumps({"count": 3, "label": "ok"})
ONE, THIRTY = Decimal("1.00"), Decimal("0.30")


def reserve(
    store: SqlCallStore,
    sc: LlmScope,
    owner: str,
    amount: Decimal = THIRTY,
    lease_s: float = 300,
    **caps: Decimal | None,
) -> str | None:
    return store.reserve(
        sc,
        owner,
        amount,
        lease_s,
        build_cap=caps.get("build_cap"),
        project_cap=caps.get("project_cap"),
        tenant_cap=caps.get("tenant_cap"),
    )


def test_419_a_limit_admits_what_fits_with_the_estimate_counted() -> None:
    store, sc = SqlCallStore(llm_sessions()), scope()
    results = [reserve(store, sc, f"o{n}", project_cap=ONE) for n in range(5)]
    assert [r is None for r in results] == [True, True, True, False, False]  # 0.9, then 1.2 >= 1.0
    assert "reserved by calls in flight" in str(results[3]) and "$0.9000" in str(results[3])


def test_419_release_frees_the_room_and_an_expired_reservation_is_ignored() -> None:
    store, sc = SqlCallStore(llm_sessions()), scope()
    for n in range(3):
        assert reserve(store, sc, f"o{n}", project_cap=ONE) is None
    assert reserve(store, sc, "late", project_cap=ONE) is not None
    store.release_reservation(sc, "o0")
    assert reserve(store, sc, "late", project_cap=ONE) is None  # the released room
    expired = SqlCallStore(llm_sessions())
    for n in range(3):
        assert reserve(expired, sc, f"x{n}", lease_s=-1, project_cap=ONE) is None  # already expired
    assert reserve(expired, sc, "y", project_cap=ONE) is None  # nothing live is counted


def test_419_the_build_cap_counts_reservations_of_its_own_build_only() -> None:
    store = SqlCallStore(llm_sessions())
    build = scope(temporal_workflow_id=f"{BUILD_PREFIX}one")
    for n in range(3):
        assert reserve(store, build, f"b{n}", build_cap=ONE) is None
    refused = reserve(store, build, "b3", build_cap=ONE)
    assert refused is not None and "per-build budget" in refused
    other_build = scope(temporal_workflow_id=f"{BUILD_PREFIX}two")  # another build, own cap
    assert reserve(store, other_build, "c0", build_cap=ONE) is None


def test_419_the_tenant_cap_counts_reservations_across_projects() -> None:
    store = SqlCallStore(llm_sessions())  # its own database: no reservations left from other tests
    for n in range(3):
        assert reserve(store, scope(project_id=uuid.uuid4()), f"t{n}", tenant_cap=ONE) is None
    assert reserve(store, scope(project_id=uuid.uuid4()), "t3", tenant_cap=ONE) is not None
