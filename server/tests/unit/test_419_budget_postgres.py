"""#419 PR2: budget reservations under real concurrency, on PostgreSQL.

Needs a scratch superuser DSN in `SCHEMA_CHECK_TEST_DSN` (CI's unit job has one) and skips without
it; each test gets a database of its own, migrated to head and dropped afterwards. The mock LLM
only: no real model.
"""

import asyncio
import json
import os
import threading
import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from llm_db import completion, make_client, scope
from pydantic import BaseModel, ConfigDict
from sbam_api.llm.models import LlmBudgetReservation, LlmCall
from sbam_contracts.budget import BUILD_PREFIX
from sbam_workers.llm.budget import BudgetExceeded
from sbam_workers.llm.store import LlmScope, SqlCallStore
from sqlalchemy import func, select
from test_419_llm_inflight_postgres import Db, SlowBifrost

DSN = os.environ.get("SCHEMA_CHECK_TEST_DSN")
pytestmark = pytest.mark.skipif(
    DSN is None, reason="SCHEMA_CHECK_TEST_DSN names no scratch PostgreSQL"
)
GOOD = json.dumps({"count": 3, "label": "ok"})
ONE, THIRTY = Decimal("1.00"), Decimal("0.30")


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    count: int
    label: str


@pytest.fixture
def db() -> Iterator[Db]:
    assert DSN is not None
    database = Db(DSN)
    yield database
    database.close()


def reserve(
    store: SqlCallStore, sc: LlmScope, owner: str, lease_s: float = 300, **caps: Decimal | None
) -> str | None:
    return store.reserve(
        sc,
        owner,
        THIRTY,
        lease_s,
        build_cap=caps.get("build_cap"),
        project_cap=caps.get("project_cap"),
        tenant_cap=caps.get("tenant_cap"),
    )


def test_419_t05_ten_concurrent_reserves_admit_exactly_what_fits(db: Db) -> None:
    store, sc = SqlCallStore(db.sessions), scope()
    start, results, lock = threading.Barrier(10), [], threading.Lock()

    def fire(n: int) -> None:
        start.wait()
        refusal = reserve(store, sc, f"owner-{n}", project_cap=ONE)
        with lock:
            results.append(refusal)

    threads = [threading.Thread(target=fire, args=(n,)) for n in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert len(results) == 10
    assert sum(1 for r in results if r is None) == 3  # 0.9 fits under 1.00, a fourth (1.2) does not
    assert sum(1 for r in results if r is not None) == 7
    assert db.count(LlmBudgetReservation) == 3


def test_419_t06_release_frees_the_room_for_the_next_reserve(db: Db) -> None:
    store, sc = SqlCallStore(db.sessions), scope()
    for n in range(3):
        assert reserve(store, sc, f"o{n}", project_cap=ONE) is None
    assert reserve(store, sc, "next", project_cap=ONE) is not None
    store.release_reservation(sc, "o1")
    assert reserve(store, sc, "next", project_cap=ONE) is None
    assert db.count(LlmBudgetReservation) == 3


def test_419_t07_an_expired_reservation_is_ignored(db: Db) -> None:
    store, sc = SqlCallStore(db.sessions), scope()
    for n in range(3):
        assert (
            reserve(store, sc, f"dead{n}", lease_s=-1, project_cap=ONE) is None
        )  # a crashed worker
    for n in range(3):
        assert (
            reserve(store, sc, f"live{n}", project_cap=ONE) is None
        )  # the dead ones count for nothing
    assert reserve(store, sc, "over", project_cap=ONE) is not None


async def ask(client: Any, sc: LlmScope, rfq: str) -> Any:
    return await client.run(
        alias="sbam-sow", prompt_id="smoke", output_type=Answer, context={"rfq": rfq}, scope=sc
    )


def test_419_t08_concurrent_runs_never_spend_past_the_limit_plus_the_estimate_error(
    db: Db,
) -> None:
    """Eight different inputs start together against a $1.00 project budget; each costs $0.30 and
    reserves $0.30 (the default estimate), so exactly three may run. Recorded spend stays under the
    limit (it could only exceed it by the estimate's error, here zero)."""
    bifrost = SlowBifrost([completion(GOOD, cost={"total_cost": 0.3})], delay=0.5)
    client, _ = make_client(
        bifrost,
        sessions=db.sessions,
        llm_project_budget_usd="1.00",
        llm_reserve_default_usd="0.30",
    )

    async def burst() -> list[Any]:
        return await asyncio.gather(
            *(ask(client, scope(), f"input {n}") for n in range(8)), return_exceptions=True
        )

    results = asyncio.run(burst())
    refused = [r for r in results if isinstance(r, BudgetExceeded)]
    done = [r for r in results if not isinstance(r, BaseException)]
    assert len(done) == 3 and len(refused) == 5, results
    assert len(bifrost.requests) == 3  # a refused call never reaches the model
    with db.sessions() as session:
        spent = session.scalar(select(func.sum(LlmCall.cost_usd)))
    assert Decimal(str(spent)) <= Decimal("1.00") + Decimal("0.30")  # the issue's bound
    assert db.count(LlmBudgetReservation) == 0  # all released


def test_419_t09_the_build_cap_counts_reservations_of_its_own_build_only(db: Db) -> None:
    store = SqlCallStore(db.sessions)
    build = scope(temporal_workflow_id=f"{BUILD_PREFIX}{uuid.uuid4()}")
    for n in range(3):
        assert reserve(store, build, f"b{n}", build_cap=ONE) is None
    refused = reserve(store, build, "b3", build_cap=ONE)
    assert refused is not None and "per-build budget" in refused
    other = scope(temporal_workflow_id=f"{BUILD_PREFIX}{uuid.uuid4()}")  # another build, own cap
    assert reserve(store, other, "c0", build_cap=ONE) is None


def test_419_t09_the_tenant_cap_counts_reservations_across_projects(db: Db) -> None:
    store = SqlCallStore(db.sessions)
    for n in range(3):
        assert reserve(store, scope(project_id=uuid.uuid4()), f"t{n}", tenant_cap=ONE) is None
    assert reserve(store, scope(project_id=uuid.uuid4()), "t3", tenant_cap=ONE) is not None
