"""#419 PR2b: `run()` reserves its estimated cost while the model runs and always releases it."""

import asyncio
import json
from decimal import Decimal
from typing import Any

import httpx
import pytest
from llm_db import FakeBifrost, completion, llm_sessions, make_client, scope
from pydantic import BaseModel, ConfigDict
from sbam_api.llm.models import LlmBudgetReservation
from sbam_workers.llm.budget import BudgetExceeded
from sbam_workers.llm.store import LlmScope, SqlCallStore
from sqlalchemy import func, select
from test_419_budget_reservations import reserve

GOOD = json.dumps({"count": 3, "label": "ok"})
ONE, THIRTY = Decimal("1.00"), Decimal("0.30")


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    count: int
    label: str


def test_419_recorded_spend_counts_with_the_reservations() -> None:
    bifrost = FakeBifrost([completion(GOOD, cost={"total_cost": 0.5})])
    client, sessions = make_client(bifrost, llm_project_budget_usd="1")
    asyncio.run(ask(client, scope(), "A"))  # 0.5 recorded
    store = SqlCallStore(sessions)
    assert reserve(store, scope(), "o1", Decimal("0.30"), project_cap=ONE) is None  # 0.8
    assert reserve(store, scope(), "o2", Decimal("0.30"), project_cap=ONE) is not None  # 1.1


async def ask(client: Any, sc: LlmScope, rfq: str) -> Any:
    return await client.run(
        alias="sbam-sow",
        prompt_id="smoke",
        output_type=Answer,
        context={"rfq": rfq},
        scope=sc,
    )


def reservations(sessions: Any) -> int:
    with sessions() as session:
        return int(session.scalar(select(func.count()).select_from(LlmBudgetReservation)) or 0)


class SpyBifrost(FakeBifrost):
    """Counts the reservations that exist while the model call is in flight."""

    def __init__(self, replies: list[Any], sessions: Any) -> None:
        super().__init__(replies)
        self.sessions = sessions
        self.during: list[int] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.during.append(reservations(self.sessions))
        return super().__call__(request)


def test_419_run_reserves_during_the_call_and_releases_after() -> None:
    sessions = llm_sessions()
    bifrost = SpyBifrost([completion(GOOD, cost={"total_cost": 0.2})], sessions)
    client, _ = make_client(bifrost, sessions=sessions, llm_project_budget_usd="5")
    asyncio.run(ask(client, scope(), "A"))
    assert bifrost.during == [1] and reservations(sessions) == 0


def test_419_a_failed_call_still_releases_its_reservation() -> None:
    client, sessions = make_client(
        FakeBifrost([httpx.ConnectError("down")]),
        llm_project_budget_usd="5",
        llm_transport_attempts=1,
    )
    with pytest.raises(Exception):  # noqa: B017 - the transport error, whatever it is wrapped as
        asyncio.run(ask(client, scope(), "A"))
    assert reservations(sessions) == 0


def test_419_a_call_whose_estimate_does_not_fit_is_refused_before_it_runs() -> None:
    bifrost = FakeBifrost([completion(GOOD, cost={"total_cost": 0.45})])
    client, sessions = make_client(bifrost, llm_project_budget_usd="0.5")
    asyncio.run(ask(client, scope(), "A"))  # 0.45 recorded, still under 0.5
    with pytest.raises(BudgetExceeded, match="reserved by calls in flight"):
        asyncio.run(ask(client, scope(), "B"))  # 0.45 + the 0.10 default estimate >= 0.5
    assert len(bifrost.requests) == 1 and reservations(sessions) == 0


def test_419_without_a_usd_limit_nothing_is_reserved() -> None:
    client, sessions = make_client(FakeBifrost([completion(GOOD)]))
    asyncio.run(ask(client, scope(), "A"))
    assert reservations(sessions) == 0
