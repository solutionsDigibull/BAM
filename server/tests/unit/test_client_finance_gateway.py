"""`LlmClient.run()`'s admit/release cutover (`finance-authority-contract.md` §10's slice (a)):
behind `finance_gateway_enabled` + a configured `finance_account_id`, admit through a real
`FinanceGateway[str]` (a minimal in-memory `FinanceExecutor`, same contract as
`test_finance_gateway.py`'s own fake, simplified to this slice's needs: reserve, state, and the
CANCEL transition `release()` uses — no claim/publish, since this slice never calls them), release
unconditionally on the way out. Not a DB test: the executor is fake, same as `test_llm_client.py`'s
Bifrost is fake.
"""

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from llm_db import FakeBifrost, completion, make_client, scope
from pydantic import BaseModel, ConfigDict
from sbam_api.llm_admission.finance_ports import DispatchRequest
from sbam_workers.llm.budget import BudgetExceeded
from sbam_workers.llm.client import LlmClient, LlmResult, LlmTransportError
from sbam_workers.llm.finance_gateway import (
    FinanceGateway,
    FinanceRefused,
    FinanceState,
    Hold,
    PublishCall,
    ReserveCall,
    RoutineResult,
    TransitionCall,
)
from sbam_workers.llm.store import LlmScope
from sqlalchemy.orm import Session, sessionmaker

GOOD = '{"count": 3, "label": "ok"}'
ACCOUNT = uuid.uuid4()


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    count: int
    label: str


@dataclass
class _Reservation:
    state: str = "HELD"
    revision: int = 1


class FakeExecutor:
    """Just enough of `FinanceExecutor[str]` for this slice: reserve + state + CANCEL. No
    replay/cap bookkeeping (that's `test_finance_gateway.py`'s own, wider, fake) — only what
    `admit()`/`release()` exercise."""

    def __init__(self, refuse_reserve: bool = False) -> None:
        self.refuse_reserve = refuse_reserve
        self.reservations: dict[uuid.UUID, _Reservation] = {}
        self.calls: list[str] = []

    async def state(
        self, account_id: uuid.UUID, currency: str, reservation_id: uuid.UUID
    ) -> FinanceState:
        self.calls.append("state")
        r = self.reservations.get(reservation_id)
        if r is None:
            return FinanceState(1)
        return FinanceState(1, r.revision, r.state, None)

    async def saved(self, request: DispatchRequest) -> None:
        self.calls.append("saved")
        return None

    async def reserve(self, call: ReserveCall) -> RoutineResult:
        self.calls.append("reserve")
        if self.refuse_reserve:
            raise FinanceRefused
        self.reservations[call.reservation_id] = _Reservation()
        return RoutineResult("applied", call.reservation_id, 1, 2)

    async def transition(self, call: TransitionCall) -> RoutineResult:
        self.calls.append(f"transition:{call.kind}")
        r = self.reservations[call.reservation_id]
        if call.kind == "CANCEL" and r.state == "HELD":
            r.state = "RELEASED"
        r.revision += 1
        return RoutineResult("applied", call.reservation_id, r.revision, 3)

    async def publish(self, call: PublishCall, completion: object) -> RoutineResult:
        raise NotImplementedError  # unused in this slice


def hold_policy(request: DispatchRequest) -> Hold:
    return Hold("USD", Decimal("0.10"))


def _clock() -> datetime:
    return datetime(2026, 12, 15, tzinfo=UTC)


def make_gateway(executor: FakeExecutor) -> FinanceGateway[str]:
    return FinanceGateway(executor, hold_policy, clock=_clock)


def gated_client(
    executor: FakeExecutor, bifrost: FakeBifrost, **over: Any
) -> tuple[LlmClient, sessionmaker[Session]]:
    gateway = make_gateway(executor)
    return make_client(
        bifrost,
        finance_gateway=gateway,
        finance_gateway_enabled=True,
        finance_account_id=ACCOUNT,
        **over,
    )


def run(client: LlmClient, sc: LlmScope) -> LlmResult[Answer]:
    return asyncio.run(
        client.run(
            scope=sc,
            alias="sbam-sow",
            prompt_id="smoke",
            output_type=Answer,
            context={"rfq": "Quote 12 cables"},
        )
    )


def test_disabled_by_default_the_gateway_is_never_touched() -> None:
    executor = FakeExecutor()
    gateway = make_gateway(executor)
    bifrost = FakeBifrost([completion(GOOD, cost=0.01)])
    client, _ = make_client(bifrost, finance_gateway=gateway)  # finance_gateway_enabled default off
    run(client, scope())
    assert executor.calls == []


def test_flag_on_without_an_account_id_is_a_noop() -> None:
    executor = FakeExecutor()
    gateway = make_gateway(executor)
    bifrost = FakeBifrost([completion(GOOD, cost=0.01)])
    client, _ = make_client(bifrost, finance_gateway=gateway, finance_gateway_enabled=True)
    run(client, scope())
    assert executor.calls == []


def test_admitted_call_releases_the_hold_on_success() -> None:
    executor = FakeExecutor()
    bifrost = FakeBifrost([completion(GOOD, cost=0.01)])
    client, _ = gated_client(executor, bifrost)
    result = run(client, scope())
    assert result.output == Answer(count=3, label="ok")
    assert executor.calls.count("reserve") == 1
    assert executor.calls.count("transition:CANCEL") == 1
    (reservation,) = executor.reservations.values()
    assert reservation.state == "RELEASED"


def test_denied_admission_refuses_the_call_before_any_bifrost_request() -> None:
    executor = FakeExecutor(refuse_reserve=True)
    bifrost = FakeBifrost([completion(GOOD, cost=0.01)])
    client, _ = gated_client(executor, bifrost)
    with pytest.raises(BudgetExceeded):
        run(client, scope())
    assert bifrost.requests == []
    assert "transition:CANCEL" not in executor.calls  # nothing was ever admitted to release


def test_the_hold_is_still_released_when_the_bifrost_call_itself_fails() -> None:
    executor = FakeExecutor()
    bifrost = FakeBifrost([httpx.ConnectError("down")] * 5)
    client, _ = gated_client(executor, bifrost, llm_transport_attempts=2)
    with pytest.raises(LlmTransportError):
        run(client, scope())
    assert executor.calls.count("reserve") == 1
    assert executor.calls.count("transition:CANCEL") == 1
