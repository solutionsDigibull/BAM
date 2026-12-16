"""`FinanceGateway` caller contract (t01-t10) against an in-memory `FinanceExecutor`.

The fake mimics `bam_finance.reserve_v1` / `transition_v1` (replay/conflict by operation id,
revision checks, cap under one lock, opaque refusal). No SQL, principal, grant, Bifrost or provider.
The routine itself: `test_finance_reserve_authority_postgres.py` (needs the PG fixture).
"""

import asyncio
import functools
import inspect
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sbam_api.financial_reservations import reserve_security_sql as routines
from sbam_api.llm_admission.finance_ports import DispatchRequest
from sbam_api.metering.identity import Attribution, Measurement, Observation, PhysicalEventKey
from sbam_api.metering.pricing import DispatchPriceBinding
from sbam_workers.llm import finance_gateway
from sbam_workers.llm.admission_adapter import (
    AdmissionStatus,
    AdmissionUnavailableError,
    ClaimStatus,
    DispatchUncertainError,
    OutcomeStatus,
    PreparationStatus,
    ProviderCompletion,
    SavedCompletion,
    WorkerAdmissionAdapter,
)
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
from sbam_workers.settings import WorkerSettings

NOW = datetime(2026, 12, 15, tzinfo=UTC)
H, OTHER = "sha256:" + "a" * 64, "sha256:" + "b" * 64
INVOCATION, ATTEMPT, TENANT, PROJECT, ACCOUNT, PRICE, PRODUCER = (
    uuid.UUID(int=i) for i in range(1301, 1308)
)
ATTRIBUTION = Attribution(TENANT, PROJECT, attempt_id=ATTEMPT)
REQUEST = DispatchRequest(
    INVOCATION,
    ATTEMPT,
    H,
    1,
    ATTRIBUTION,
    DispatchPriceBinding(PRICE, H, ACCOUNT, "fixture-model", NOW),
)
SAVED = SavedCompletion("synthetic result", H)


def observation(attribution: Attribution = ATTRIBUTION) -> Observation:
    return Observation(
        PhysicalEventKey(PRODUCER, "v1", "provider-effect"),
        attribution,
        (Measurement("output/v1", "TOKEN", None, "UNKNOWN"),),
        NOW,
        H,
    )


COMPLETION = ProviderCompletion(SAVED, observation())


@dataclass
class Reservation:
    amount: Decimal
    dispatch: uuid.UUID
    state: str = "HELD"
    revision: int = 1
    claim_id: uuid.UUID | None = None


class FakeExecutor:
    """Routine semantics in memory; `fail` injects a non-refusal failure per method name."""

    def __init__(self, cap: str = "100") -> None:
        self.cap, self.held, self.revision = Decimal(cap), Decimal(0), 1
        self.reservations: dict[uuid.UUID, Reservation] = {}
        self.events: dict[uuid.UUID, tuple[tuple[object, ...], RoutineResult]] = {}
        self.settled: dict[uuid.UUID, str] = {}
        self.saved_by_dispatch: dict[uuid.UUID, SavedCompletion[str]] = {}
        self.calls: list[str] = []
        self.fail: set[str] = set()
        self.lock = asyncio.Lock()

    def _enter(self, name: str) -> None:
        self.calls.append(name)
        if name in self.fail:
            raise RuntimeError("synthetic-private-executor-detail")

    async def state(
        self, account_id: uuid.UUID, currency: str, reservation_id: uuid.UUID
    ) -> FinanceState:
        self._enter("state")
        r = self.reservations.get(reservation_id)
        if r is None:
            return FinanceState(self.revision)
        return FinanceState(self.revision, r.revision, r.state, r.claim_id)

    async def saved(self, request: DispatchRequest) -> SavedCompletion[str] | None:
        self._enter("saved")
        return self.saved_by_dispatch.get(request.dispatch_id)

    async def reserve(self, call: ReserveCall) -> RoutineResult:
        self._enter("reserve")
        async with self.lock:
            fp = (call.reservation_id, call.dispatch_id, call.account_id, call.amount)
            if call.operation_id in self.events:
                prior_fp, prior = self.events[call.operation_id]
                if prior_fp != fp:
                    raise FinanceRefused
                return replace(prior, outcome="replay")
            if any(r.dispatch == call.dispatch_id for r in self.reservations.values()):
                raise FinanceRefused  # a dispatch is reserved exactly once
            if call.expected_revision != self.revision or self.held + call.amount > self.cap:
                raise FinanceRefused
            self.reservations[call.reservation_id] = Reservation(call.amount, call.dispatch_id)
            self.held += call.amount
            self.revision += 1
            out = RoutineResult("applied", call.reservation_id, 1, self.revision)
            self.events[call.operation_id] = (fp, out)
            return out

    async def transition(self, call: TransitionCall) -> RoutineResult:
        self._enter(f"transition:{call.kind}")
        async with self.lock:
            fp = (call.reservation_id, call.kind, call.expected_reservation_revision, call.claim_id)
            if call.operation_id in self.events:
                prior_fp, prior = self.events[call.operation_id]
                if prior_fp != fp:
                    raise FinanceRefused
                return replace(prior, outcome="replay")
            r = self.reservations.get(call.reservation_id)
            if (
                r is None
                or call.expected_budget_revision != self.revision
                or call.expected_reservation_revision != r.revision
            ):
                raise FinanceRefused
            if call.kind == "CLAIM" and r.state == "HELD":
                r.state, r.claim_id = "CLAIMED", call.claim_id
            elif call.kind == "UNCERTAIN" and r.state == "CLAIMED" and r.claim_id == call.claim_id:
                r.state = "UNCERTAIN"
            elif call.kind == "CANCEL" and r.state == "HELD":
                r.state, self.held = "RELEASED", self.held - r.amount
            else:
                raise FinanceRefused
            r.revision += 1
            self.revision += 1
            out = RoutineResult("applied", call.reservation_id, r.revision, self.revision)
            self.events[call.operation_id] = (fp, out)
            return out

    async def publish(
        self, call: PublishCall, completion: ProviderCompletion[str]
    ) -> RoutineResult:
        self._enter("publish")
        r = self.reservations.get(call.reservation_id)
        if r is None or r.state != "CLAIMED" or r.claim_id != call.claim_id:
            raise FinanceRefused
        self.settled[call.reservation_id] = call.result_sha256
        self.saved_by_dispatch[r.dispatch] = completion.saved
        return RoutineResult("applied", call.reservation_id, r.revision, self.revision)


def sync(test: Callable[[], Awaitable[None]]) -> Callable[[], None]:
    """No async pytest plugin in this repo: run each coroutine test to completion."""

    @functools.wraps(test)
    def run() -> None:
        async def invoke() -> None:
            await test()

        asyncio.run(invoke())

    return run


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def hold_policy(request: DispatchRequest) -> Hold:
    return Hold("USD", Decimal("10"))


def make(
    cap: str = "100", clock: Clock | None = None
) -> tuple[FakeExecutor, FinanceGateway[str], Clock]:
    clock = clock or Clock()
    executor = FakeExecutor(cap)
    return executor, FinanceGateway(executor, hold_policy, clock=clock), clock


class Sender:
    def __init__(
        self, completion: ProviderCompletion[str] = COMPLETION, fail: bool = False
    ) -> None:
        self.sent: list[uuid.UUID] = []
        self.completion, self.fail = completion, fail

    async def __call__(self, dispatch_id: uuid.UUID) -> ProviderCompletion[str]:
        self.sent.append(dispatch_id)
        if self.fail:
            raise ConnectionError("provider down")
        return self.completion


def adapter(gateway: FinanceGateway[str], clock: Clock) -> WorkerAdmissionAdapter[str]:
    return WorkerAdmissionAdapter(gateway, clock=clock)


# --- t01-t10: the caller contract ------------------------------------------------------------


@sync
async def test_t01_happy_path_prepare_admit_claim_send_publish() -> None:
    ex, gw, clock = make()
    send = Sender()
    outcome = await adapter(gw, clock).execute(REQUEST, send)
    assert outcome.status is OutcomeStatus.COMPLETED and outcome.saved == SAVED
    assert send.sent == [ATTEMPT]
    order = [c for c in ex.calls if c != "state"]
    assert order == ["saved", "reserve", "transition:CLAIM", "publish"]
    (reservation,) = ex.reservations.values()
    assert reservation.state == "CLAIMED" and ex.held == Decimal(10) and ex.settled


@sync
async def test_t02_replay_skips_send_and_touches_no_budget() -> None:
    ex, gw, clock = make()
    await adapter(gw, clock).execute(REQUEST, Sender())
    before = (ex.held, ex.revision, len(ex.events))
    send = Sender()
    outcome = await adapter(gw, clock).execute(REQUEST, send)  # a fresh adapter, same request
    assert outcome.status is OutcomeStatus.REPLAY and outcome.saved == SAVED
    assert send.sent == [] and (ex.held, ex.revision, len(ex.events)) == before


@sync
async def test_t03_over_cap_is_denied_before_any_send() -> None:
    ex, gw, clock = make(cap="5")
    send = Sender()
    outcome = await adapter(gw, clock).execute(REQUEST, send)
    assert outcome.status is OutcomeStatus.DENIED
    assert send.sent == [] and not ex.reservations and ex.held == 0
    assert "transition:CLAIM" not in ex.calls


@sync
async def test_t04_lost_claim_race_sends_exactly_once() -> None:
    ex, gw, clock = make()
    send = Sender()
    results = await asyncio.gather(
        adapter(gw, clock).execute(REQUEST, send),
        adapter(gw, clock).execute(REQUEST, send),
        return_exceptions=True,
    )
    assert len(send.sent) == 1  # only the fresh WON claim may send
    statuses = [r.status for r in results if not isinstance(r, BaseException)]
    assert OutcomeStatus.COMPLETED in statuses
    (reservation,) = ex.reservations.values()
    assert reservation.state == "CLAIMED"  # never claimed twice


@sync
async def test_t05_send_failure_keeps_the_reservation_uncertain_not_released() -> None:
    ex, gw, clock = make()
    with pytest.raises(DispatchUncertainError) as raised:
        await adapter(gw, clock).execute(REQUEST, Sender(fail=True))
    assert raised.value.uncertainty_recorded is True
    (reservation,) = ex.reservations.values()
    assert reservation.state == "UNCERTAIN" and ex.held == Decimal(10)
    assert "transition:CANCEL" not in ex.calls and not ex.settled


@sync
async def test_t06_publish_failure_after_send_is_recorded_uncertain() -> None:
    ex, gw, clock = make()
    ex.fail.add("publish")
    send = Sender()
    with pytest.raises(DispatchUncertainError) as raised:
        await adapter(gw, clock).execute(REQUEST, send)
    assert len(send.sent) == 1 and raised.value.uncertainty_recorded is True
    (reservation,) = ex.reservations.values()
    assert reservation.state == "UNCERTAIN" and ex.held == Decimal(10) and not ex.settled
    # a later attempt never re-sends: the claimed request stays uncertain
    again = Sender()
    outcome = await adapter(gw, clock).execute(REQUEST, again)
    assert outcome.status is OutcomeStatus.UNCERTAIN and again.sent == []


@sync
async def test_t07_stale_claim_is_never_sent() -> None:
    ex, gw, _ = make()

    class Slow(Clock):
        """Adapter clock: past the claim's 30s validity once the claim exists."""

        def __call__(self) -> datetime:
            return self.now + (
                timedelta(seconds=45) if "transition:CLAIM" in ex.calls else timedelta()
            )

    send = Sender()
    with pytest.raises(DispatchUncertainError):
        await WorkerAdmissionAdapter(gw, clock=Slow()).execute(REQUEST, send)
    assert send.sent == []
    (reservation,) = ex.reservations.values()
    assert reservation.state == "UNCERTAIN"  # held, not released, not sent


@sync
async def test_t08_no_silent_fallback_to_the_legacy_path() -> None:
    ex, gw, clock = make()
    ex.fail.add("saved")  # the finance authority cannot be reached
    send = Sender()
    outcome = await adapter(gw, clock).execute(REQUEST, send)
    assert outcome.status is OutcomeStatus.UNCERTAIN and send.sent == []
    assert not ex.reservations
    source = inspect.getsource(finance_gateway)
    assert not re.search(r"^\s*(from|import)\s+\S*\b(store|budget|client)\b", source, re.M)
    assert (await gw.prepare(REQUEST)).backend == "FINANCIAL"  # always explicit, never LEGACY


@sync
async def test_t09_receipts_for_another_request_are_refused() -> None:
    ex, gw, clock = make()
    other = replace(REQUEST, request_sha256=OTHER)
    admission = await gw.admit(REQUEST)
    assert admission.status is AdmissionStatus.COMMITTED
    claim = await gw.claim(other, admission)  # admission belongs to REQUEST, not `other`
    assert claim.status is ClaimStatus.DENIED
    assert ex.reservations[admission.reservation_id].state == "HELD"  # type: ignore[index]
    # evidence attributed to a different attempt is refused by the adapter, claim goes uncertain
    stray = ProviderCompletion(
        SAVED, observation(Attribution(TENANT, PROJECT, attempt_id=uuid.UUID(int=9)))
    )
    with pytest.raises(DispatchUncertainError):
        await adapter(gw, clock).execute(REQUEST, Sender(stray))


@sync
async def test_t10_single_use_and_a_won_claim_is_not_replayable() -> None:
    _, gw, clock = make()
    one = adapter(gw, clock)
    await one.execute(REQUEST, Sender())
    with pytest.raises(AdmissionUnavailableError):
        await one.execute(REQUEST, Sender())  # the adapter is single use
    # the gateway never mints a second fresh claim for the same reservation
    admission = await gw.admit(REQUEST)  # replay of the admit: same reservation
    again = await gw.claim(REQUEST, admission)
    assert again.status is ClaimStatus.REPLAY and again.claim_id is None


# --- gateway-specific guards -----------------------------------------------------------------


@sync
async def test_refusal_is_denied_but_any_other_failure_is_unknown() -> None:
    ex, gw, _ = make()
    ex.fail.add("reserve")
    assert (await gw.admit(REQUEST)).status is AdmissionStatus.UNKNOWN
    _, gw2, _ = make(cap="1")
    assert (await gw2.admit(REQUEST)).status is AdmissionStatus.DENIED


@sync
async def test_admit_replay_is_the_same_reservation_and_conflicting_reuse_is_refused() -> None:
    ex, gw, _ = make()
    first = await gw.admit(REQUEST)
    second = await gw.admit(REQUEST)
    assert first == second and ex.held == Decimal(10) and len(ex.reservations) == 1
    # same dispatch, a changed economic request: the routine refuses a second hold
    bigger = FinanceGateway(ex, lambda r: Hold("USD", Decimal("20")), clock=Clock())
    assert (await bigger.admit(REQUEST)).status is AdmissionStatus.DENIED
    assert ex.held == Decimal(10)


@sync
async def test_refused_claim_releases_the_unclaimed_hold() -> None:
    ex, gw, _ = make()
    admission = await gw.admit(REQUEST)
    original = ex.transition

    async def stale(call: TransitionCall) -> RoutineResult:
        if call.kind == "CLAIM":
            ex.revision += 1  # a concurrent writer moved the budget: the claim is refused
        return await original(call)

    ex.transition = stale  # type: ignore[method-assign]
    claim = await gw.claim(REQUEST, admission)
    assert claim.status is ClaimStatus.DENIED
    assert ex.held == 0 and next(iter(ex.reservations.values())).state == "RELEASED"


@sync
async def test_prepare_never_lets_a_claimed_request_send_again() -> None:
    _, gw, _ = make()
    admission = await gw.admit(REQUEST)
    await gw.claim(REQUEST, admission)
    assert (await gw.prepare(REQUEST)).status is PreparationStatus.UNCERTAIN


@sync
async def test_uncertain_is_idempotent_and_needs_the_requests_own_claim() -> None:
    ex, gw, _ = make()
    claim = await gw.claim(REQUEST, await gw.admit(REQUEST))
    await gw.uncertain(REQUEST, claim, "x")
    await gw.uncertain(REQUEST, claim, "x")
    assert next(iter(ex.reservations.values())).state == "UNCERTAIN"
    with pytest.raises(ValueError):
        await gw.uncertain(replace(REQUEST, request_sha256=OTHER), claim, "x")


@sync
async def test_release_frees_a_held_reservation() -> None:
    ex, gw, _ = make()
    await gw.admit(REQUEST)
    assert await gw.release(REQUEST) is True
    assert ex.held == 0 and next(iter(ex.reservations.values())).state == "RELEASED"


@sync
async def test_release_is_a_noop_true_for_a_claimed_reservation() -> None:
    ex, gw, _ = make()
    admission = await gw.admit(REQUEST)
    await gw.claim(REQUEST, admission)
    assert await gw.release(REQUEST) is True
    assert next(iter(ex.reservations.values())).state == "CLAIMED"  # untouched, not cancelled


@sync
async def test_release_is_idempotent() -> None:
    ex, gw, _ = make()
    await gw.admit(REQUEST)
    assert await gw.release(REQUEST) is True
    assert await gw.release(REQUEST) is True  # already RELEASED: a no-op, still True
    assert ex.held == 0


@sync
async def test_release_never_raises_and_reports_failure() -> None:
    ex, gw, _ = make()
    await gw.admit(REQUEST)
    ex.fail.add("transition:CANCEL")
    assert await gw.release(REQUEST) is False  # the hold stays; caller must log this
    assert next(iter(ex.reservations.values())).state == "HELD"


@sync
async def test_release_retries_once_against_a_fresh_revision_then_succeeds() -> None:
    ex, gw, _ = make()
    await gw.admit(REQUEST)
    calls = {"n": 0}
    original = ex.transition

    async def flaky(call: TransitionCall) -> RoutineResult:
        if call.kind == "CANCEL" and calls["n"] == 0:
            calls["n"] += 1
            raise FinanceRefused  # first attempt: stale budget revision, as if raced
        return await original(call)

    ex.transition = flaky  # type: ignore[method-assign]
    assert await gw.release(REQUEST) is True
    assert ex.held == 0 and next(iter(ex.reservations.values())).state == "RELEASED"


@sync
async def test_release_gives_up_after_one_retry() -> None:
    ex, gw, _ = make()
    await gw.admit(REQUEST)
    original = ex.transition

    async def always_refuse(call: TransitionCall) -> RoutineResult:
        if call.kind == "CANCEL":
            raise FinanceRefused
        return await original(call)

    ex.transition = always_refuse  # type: ignore[method-assign]
    assert await gw.release(REQUEST) is False
    assert next(iter(ex.reservations.values())).state == "HELD"


def test_claim_ttl_is_bounded_by_the_adapter_contract() -> None:
    with pytest.raises(ValueError):
        FinanceGateway(FakeExecutor(), hold_policy, clock=Clock(), claim_ttl=timedelta(seconds=61))


def test_call_dataclasses_match_the_routine_signatures() -> None:
    def arity(signature: str) -> int:
        inner = signature[signature.index("(") + 1 : signature.rindex(")")]
        return len(inner.split(","))

    assert len(ReserveCall.__dataclass_fields__) == arity(routines.RESERVE_SIGNATURE)
    assert len(TransitionCall.__dataclass_fields__) == arity(routines.TRANSITION_SIGNATURE)


def test_only_the_reviewed_slice_a_wiring_references_the_gateway() -> None:
    """`client.py:run()` is now the one approved caller (`finance-authority-contract.md` §10's
    slice (a), reviewer-accepted 2026-12-15), `finance_request.py` builds what it needs, and
    `finance_executor.py` is the sibling executor (no caller of its own). Anything else in
    `workers/sbam_workers/llm/` mentioning either name would be a SECOND, un-reviewed caller —
    still a real thing to catch, just not what this guard checked before the wiring landed."""
    workers = Path(finance_gateway.__file__).parent
    allowed = {"finance_gateway.py", "finance_executor.py", "finance_request.py", "client.py"}
    offenders = [
        p.name
        for p in workers.glob("*.py")
        if p.name not in allowed
        and (
            "finance_gateway" in p.read_text("utf-8") or "finance_executor" in p.read_text("utf-8")
        )
    ]
    assert offenders == []


def test_the_gateway_is_off_and_unconfigured_by_default() -> None:
    """The real activation gate, now that `client.py` wires a caller: both must be explicitly set
    for anything to happen (`finance-authority-contract.md` §10's two named, blocking
    preconditions mean this must stay true until they are resolved)."""
    conf = WorkerSettings(  # type: ignore[call-arg]
        _env_file=None, temporal_host="temporal:7233", database_url="sqlite://"
    )
    assert conf.finance_gateway_enabled is False
    assert conf.finance_account_id is None
