"""In-memory trusted gateway simulation. No actual authority, SQL, Bifrost or provider."""

import asyncio
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import pytest
from sbam_api.llm_admission.finance_ports import DispatchRequest
from sbam_api.metering.identity import Attribution, Measurement, Observation, PhysicalEventKey
from sbam_api.metering.pricing import DispatchPriceBinding
from sbam_workers.llm.admission_adapter import (
    AdapterOutcome,
    AdmissionReceipt,
    AdmissionStatus,
    AdmissionUnavailableError,
    ClaimReceipt,
    ClaimStatus,
    DispatchUncertainError,
    OutcomeStatus,
    Preparation,
    PreparationStatus,
    ProviderCompletion,
    PublicationReceipt,
    PublicationStatus,
    SavedCompletion,
    WorkerAdmissionAdapter,
)

NOW = datetime(2026, 12, 5, tzinfo=UTC)
H = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64
INVOCATION, ATTEMPT, TENANT, PROJECT, ACCOUNT, PRICE, HOLD, CLAIM, PRODUCER = (
    uuid.UUID(int=i) for i in range(1201, 1210)
)
REQUEST = DispatchRequest(
    INVOCATION,
    ATTEMPT,
    H,
    1,
    Attribution(TENANT, PROJECT, attempt_id=ATTEMPT),
    DispatchPriceBinding(PRICE, H, ACCOUNT, "fixture-model", NOW),
)
SAVED = SavedCompletion("synthetic result", H)
OBSERVATION = Observation(
    PhysicalEventKey(PRODUCER, "v1", "provider-effect"),
    REQUEST.attribution,
    (Measurement("output/v1", "TOKEN", None, "UNKNOWN"),),
    NOW,
    H,
)
COMPLETION = ProviderCompletion(SAVED, OBSERVATION)


class Gateway:
    def __init__(self, request: DispatchRequest = REQUEST) -> None:
        self.request = request
        self.prepared: Preparation[str] = Preparation(
            self.request.fingerprint(), 1, "FINANCIAL", PreparationStatus.READY
        )
        self.admission = AdmissionReceipt(
            self.request.fingerprint(), AdmissionStatus.COMMITTED, HOLD
        )
        self.claimed = ClaimReceipt(
            self.request.fingerprint(),
            ClaimStatus.WON,
            CLAIM,
            NOW,
            NOW + timedelta(seconds=30),
            HOLD,
        )
        self.publication = PublicationReceipt(
            self.request.fingerprint(), H, PublicationStatus.COMMITTED
        )
        self.calls: list[str] = []
        self.failure: str | None = None
        self.claim_taken = False
        self.lock = asyncio.Lock()
        self.uncertainty_fails = False

    def record(self, stage: str) -> None:
        self.calls.append(stage)
        if self.failure == stage:
            raise ValueError("synthetic-private-gateway-detail")

    async def prepare(self, request: DispatchRequest) -> Preparation[str]:
        assert request == self.request
        self.record("prepare")
        return self.prepared

    async def admit(self, request: DispatchRequest) -> AdmissionReceipt:
        assert request == self.request
        self.record("admit")
        return self.admission

    async def claim(self, request: DispatchRequest, admission: AdmissionReceipt) -> ClaimReceipt:
        assert request == self.request and admission == self.admission
        async with self.lock:
            if self.claim_taken:
                self.calls.append("claim-replay")
                return ClaimReceipt(self.request.fingerprint(), ClaimStatus.REPLAY)
            self.claim_taken = True  # fault after this models lost commit acknowledgement
            self.record("claim")
            await asyncio.sleep(0)
            return self.claimed

    async def publish(
        self, request: DispatchRequest, claim: ClaimReceipt, completion: ProviderCompletion[str]
    ) -> PublicationReceipt:
        assert request == self.request and claim == self.claimed and completion.saved == SAVED
        self.record("publish")
        if self.publication.status is PublicationStatus.COMMITTED:
            self.prepared = replace(
                self.prepared, status=PreparationStatus.REPLAY, saved=completion.saved
            )
        return self.publication

    async def uncertain(self, request: DispatchRequest, claim: ClaimReceipt, reason: str) -> None:
        assert request == self.request and claim == self.claimed
        assert reason in ("SEND_OR_EVIDENCE_UNCERTAIN", "PUBLICATION_UNCERTAIN")
        self.calls.append("uncertain")
        if self.uncertainty_fails:
            raise ValueError("synthetic-private-cleanup-detail")


class Sender:
    def __init__(self) -> None:
        self.calls: list[uuid.UUID] = []
        self.failure: Literal["error", "cancel", "interrupt"] | None = None
        self.completion = COMPLETION

    async def __call__(self, dispatch: uuid.UUID) -> ProviderCompletion[str]:
        self.calls.append(dispatch)
        if self.failure == "error":
            raise ValueError("synthetic-private-provider-detail")
        if self.failure == "cancel":
            raise asyncio.CancelledError("cancelled")
        if self.failure == "interrupt":
            raise KeyboardInterrupt("interrupted")
        return self.completion


def execute(gateway: Gateway, sender: Sender) -> AdapterOutcome[str]:
    adapter = WorkerAdmissionAdapter[str](gateway, clock=lambda: NOW)
    return asyncio.run(adapter.execute(REQUEST, sender))


def test_worker_admit01_send_exactly_once_after_committed_admission_and_claim() -> None:
    gateway, sender = Gateway(), Sender()
    result = execute(gateway, sender)
    assert result.status is OutcomeStatus.COMPLETED and result.saved == SAVED
    assert sender.calls == [ATTEMPT] and gateway.calls == ["prepare", "admit", "claim", "publish"]
    assert not hasattr(gateway, "release") and not hasattr(gateway, "legacy")


def test_worker_admit02_authorized_result_replay_never_admits_claims_or_sends() -> None:
    gateway, sender = Gateway(), Sender()
    assert execute(gateway, sender).status is OutcomeStatus.COMPLETED
    gateway.calls.clear()
    assert execute(gateway, sender).status is OutcomeStatus.REPLAY
    assert gateway.calls == ["prepare"] and sender.calls == [ATTEMPT]


@pytest.mark.parametrize("status", [PreparationStatus.DENIED, PreparationStatus.UNCERTAIN])
def test_worker_admit03_preparation_refusal_cannot_fall_back(status: PreparationStatus) -> None:
    gateway, sender = Gateway(), Sender()
    gateway.prepared = replace(gateway.prepared, status=status)
    result = execute(gateway, sender)
    assert result.saved is None and gateway.calls == ["prepare"] and sender.calls == []


@pytest.mark.parametrize("status", [AdmissionStatus.DENIED, AdmissionStatus.UNKNOWN])
def test_worker_admit04_no_send_on_uncommitted_admission(status: AdmissionStatus) -> None:
    gateway, sender = Gateway(), Sender()
    gateway.admission = replace(gateway.admission, status=status, reservation_id=None)
    assert execute(gateway, sender).saved is None
    assert gateway.calls == ["prepare", "admit"] and sender.calls == []


@pytest.mark.parametrize("status", [ClaimStatus.DENIED, ClaimStatus.UNKNOWN, ClaimStatus.REPLAY])
def test_worker_admit05_old_or_uncertain_claim_is_not_send_permission(status: ClaimStatus) -> None:
    gateway, sender = Gateway(), Sender()
    gateway.claimed = ClaimReceipt(REQUEST.fingerprint(), status)
    assert execute(gateway, sender).saved is None and sender.calls == []


@pytest.mark.parametrize("stage", ["prepare", "admit", "claim"])
def test_worker_admit06_gateway_faults_redact_and_never_retry_or_send(stage: str) -> None:
    gateway, sender = Gateway(), Sender()
    gateway.failure = stage
    with pytest.raises(AdmissionUnavailableError) as caught:
        execute(gateway, sender)
    assert caught.value.__context__ is None and "synthetic-private" not in str(caught.value)
    assert sender.calls == [] and gateway.calls.count(stage) == 1
    if stage == "claim":
        gateway.failure = None
        assert execute(gateway, sender).status is OutcomeStatus.UNCERTAIN
        assert sender.calls == []  # lost ACK cannot make a second fresh winner


@pytest.mark.parametrize(
    "change", [{"backend": "LEGACY"}, {"mode_generation": 2}, {"request_fingerprint": OTHER}]
)
def test_worker_admit07_original_backend_generation_and_request_cannot_change(
    change: dict[str, Any],
) -> None:
    gateway, sender = Gateway(), Sender()
    gateway.prepared = replace(gateway.prepared, **change)
    with pytest.raises(AdmissionUnavailableError):
        execute(gateway, sender)
    assert sender.calls == [] and gateway.calls == ["prepare"]


@pytest.mark.parametrize("elapsed", [-31, 30])
def test_worker_admit08_future_or_expired_claim_sends_nothing_retains_exposure(
    elapsed: int,
) -> None:
    gateway, sender = Gateway(), Sender()
    adapter = WorkerAdmissionAdapter[str](gateway, clock=lambda: NOW + timedelta(seconds=elapsed))
    with pytest.raises(DispatchUncertainError):
        asyncio.run(adapter.execute(REQUEST, sender))
    assert sender.calls == [] and gateway.calls[-1] == "uncertain"


@pytest.mark.parametrize("record_failure", [False, True])
def test_worker_admit09_provider_failure_and_uncertainty_failure_never_refund(
    record_failure: bool,
) -> None:
    gateway, sender = Gateway(), Sender()
    gateway.uncertainty_fails = record_failure
    sender.failure = "error"
    with pytest.raises(DispatchUncertainError) as caught:
        execute(gateway, sender)
    assert caught.value.__context__ is None and "synthetic-private" not in str(caught.value)
    assert sender.calls == [ATTEMPT] and gateway.calls[-1] == "uncertain"
    assert execute(gateway, sender).status is OutcomeStatus.UNCERTAIN
    assert sender.calls == [ATTEMPT]


@pytest.mark.parametrize(
    "failure,exception", [("cancel", asyncio.CancelledError), ("interrupt", KeyboardInterrupt)]
)
def test_worker_admit10_cancellation_preserves_baseexception_and_held_effect(
    failure: Literal["cancel", "interrupt"], exception: type[BaseException]
) -> None:
    gateway, sender = Gateway(), Sender()
    sender.failure = failure
    with pytest.raises(exception) as caught:
        execute(gateway, sender)
    assert "claimed exposure retained" in caught.value.__notes__[0]
    assert gateway.calls[-1] == "uncertain" and sender.calls == [ATTEMPT]


@pytest.mark.parametrize("status", [PublicationStatus.DENIED, PublicationStatus.UNKNOWN])
def test_worker_admit11_late_denial_does_not_publish_result_or_repeat_rpc(
    status: PublicationStatus,
) -> None:
    gateway, sender = Gateway(), Sender()
    gateway.publication = replace(gateway.publication, status=status)
    assert execute(gateway, sender).saved is None
    assert sender.calls == [ATTEMPT]
    assert execute(gateway, sender).status is OutcomeStatus.UNCERTAIN
    assert sender.calls == [ATTEMPT]


def test_worker_admit12_lost_publication_ack_retains_provider_effect_and_redacts() -> None:
    gateway, sender = Gateway(), Sender()
    gateway.failure = "publish"
    with pytest.raises(DispatchUncertainError) as caught:
        execute(gateway, sender)
    assert caught.value.__context__ is None and "synthetic-private" not in str(caught.value)
    assert gateway.calls[-1] == "uncertain" and sender.calls == [ATTEMPT]


def test_worker_admit13_response_attribution_cannot_change_after_send() -> None:
    gateway, sender = Gateway(), Sender()
    sender.completion = replace(
        COMPLETION,
        observation=replace(
            OBSERVATION, attribution=replace(REQUEST.attribution, project_id=uuid.UUID(int=1299))
        ),
    )
    with pytest.raises(DispatchUncertainError):
        execute(gateway, sender)
    assert "publish" not in gateway.calls and gateway.calls[-1] == "uncertain"


def test_worker_admit14_parallel_adapters_have_one_gateway_commit_winner() -> None:
    gateway, sender = Gateway(), Sender()

    async def race() -> list[AdapterOutcome[str]]:
        return list(
            await asyncio.gather(
                *(
                    WorkerAdmissionAdapter[str](gateway, clock=lambda: NOW).execute(REQUEST, sender)
                    for _ in range(2)
                )
            )
        )

    outcomes = asyncio.run(race())
    assert sum(o.status is OutcomeStatus.COMPLETED for o in outcomes) == 1
    assert sender.calls == [ATTEMPT]


def test_worker_admit15_same_adapter_cannot_run_twice() -> None:
    gateway, sender = Gateway(), Sender()
    adapter = WorkerAdmissionAdapter[str](gateway, clock=lambda: NOW)

    async def run() -> None:
        await adapter.execute(REQUEST, sender)
        with pytest.raises(AdmissionUnavailableError):
            await adapter.execute(REQUEST, sender)

    asyncio.run(run())
    assert sender.calls == [ATTEMPT]


def test_worker_admit16_regressed_clock_after_claim_retains_hold_no_send() -> None:
    gateway, sender = Gateway(), Sender()
    instants = iter([NOW, NOW, NOW, NOW - timedelta(microseconds=1)])
    adapter = WorkerAdmissionAdapter[str](gateway, clock=lambda: next(instants))
    with pytest.raises(DispatchUncertainError):
        asyncio.run(adapter.execute(REQUEST, sender))
    assert sender.calls == [] and gateway.calls[-1] == "uncertain"


def test_worker_admit17_changed_publication_receipt_cannot_expose_response() -> None:
    gateway, sender = Gateway(), Sender()
    gateway.publication = replace(gateway.publication, result_sha256=OTHER)
    with pytest.raises(DispatchUncertainError):
        execute(gateway, sender)
    assert gateway.calls[-1] == "uncertain"


def test_worker_admit18_missing_usage_remains_unknown_no_zero_estimate_is_fabricated() -> None:
    gateway, sender = Gateway(), Sender()
    sender.completion = replace(COMPLETION, observation=None)
    assert execute(gateway, sender).status is OutcomeStatus.COMPLETED
    assert sender.calls == [ATTEMPT] and sender.completion.observation is None


@pytest.mark.parametrize("failure", [False, True])
def test_worker_admit19_uncertainty_ack_is_separate_from_provider_failure(
    failure: bool,
) -> None:
    gateway, sender = Gateway(), Sender()
    gateway.uncertainty_fails = failure
    sender.failure = "error"
    with pytest.raises(DispatchUncertainError) as caught:
        execute(gateway, sender)
    assert caught.value.uncertainty_recorded is (not failure)


def test_worker_admit20_receipts_cannot_mix_replay_or_unknown_with_send_capability() -> None:
    for status in (ClaimStatus.REPLAY, ClaimStatus.UNKNOWN, ClaimStatus.DENIED):
        with pytest.raises(ValueError):
            ClaimReceipt(REQUEST.fingerprint(), status, CLAIM, NOW, NOW + timedelta(seconds=30))
    with pytest.raises(ValueError):
        AdmissionReceipt(REQUEST.fingerprint(), AdmissionStatus.UNKNOWN, HOLD)
    with pytest.raises(ValueError):
        Preparation(REQUEST.fingerprint(), 1, "FINANCIAL", PreparationStatus.READY, SAVED)


@pytest.mark.parametrize("complete_bound", [False, True])
def test_worker_admit21_connected_bound_gate_precedes_claim_and_send(complete_bound: bool) -> None:
    from sbam_api.llm_admission.finance_ports import admission_bound
    from test_admission_finance_ports import BOUND, ENROLLMENT, PRICE
    from test_admission_finance_ports import REQUEST as FINANCE_REQUEST

    class BoundGateway(Gateway):
        async def admit(self, request: DispatchRequest) -> AdmissionReceipt:
            if not complete_bound:
                self.calls.append("bound-denied")
                return AdmissionReceipt(request.fingerprint(), AdmissionStatus.DENIED, None)
            amount = admission_bound(request, PRICE, BOUND, ENROLLMENT, now=NOW)
            assert amount > 0  # synthetic complete quote, not actual SQL reservation evidence
            self.calls.append("bound-verified")
            return await super().admit(request)

    gateway, sender = BoundGateway(FINANCE_REQUEST), Sender()
    sender.completion = replace(COMPLETION, observation=None)
    adapter = WorkerAdmissionAdapter[str](gateway, clock=lambda: NOW)
    outcome = asyncio.run(adapter.execute(FINANCE_REQUEST, sender))
    if complete_bound:
        assert outcome.status is OutcomeStatus.COMPLETED
        assert sender.calls == [FINANCE_REQUEST.dispatch_id]
        assert gateway.calls.index("bound-verified") < gateway.calls.index("claim")
    else:
        assert outcome.status is OutcomeStatus.DENIED and sender.calls == []
        assert gateway.calls == ["prepare", "bound-denied"]


def test_worker_admit22_fresh_claim_must_name_exact_committed_reservation() -> None:
    gateway, sender = Gateway(), Sender()
    gateway.claimed = replace(gateway.claimed, reservation_id=uuid.UUID(int=1299))
    with pytest.raises(AdmissionUnavailableError, match="admitted reservation"):
        execute(gateway, sender)
    assert sender.calls == [] and "publish" not in gateway.calls
    with pytest.raises(ValueError, match="exact admitted reservation"):
        replace(gateway.claimed, reservation_id=None)
