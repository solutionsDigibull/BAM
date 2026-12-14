"""Concrete `AdmissionGateway` over the finance routines, behind an injected `FinanceExecutor`.

Caller-contract implementation only. It confers NO authority of its own and is NOT wired in:
no default gateway, no `client.py` change, no SQL principal, role, grant or migration. A real
`FinanceExecutor` (a finance-principal session running `bam_finance.reserve_v1` /
`transition_v1`, and a terminal-settlement routine that does not exist yet) is the separate,
RED-gated activation step (`docs/security/finance-authority-contract.md` §7, §9).

Mapping (the adapter owns ordering and single use; this class owns the routine calls):
  prepare  -> saved result: REPLAY; else by reservation state: none/HELD READY, CLAIMED/UNCERTAIN
              UNCERTAIN (never send again), RELEASED DENIED
  admit    -> `reserve_v1`            (opaque 28000 refusal -> DENIED)
  claim    -> `transition_v1 CLAIM`   (fresh commit -> WON; already claimed -> REPLAY)
  publish  -> terminal settlement port (its own guarded commit; not part of admission)
  uncertain-> `transition_v1 UNCERTAIN` (the reservation stays held, never released)

Any failure other than the routine's opaque refusal is UNKNOWN/uncertain: never permission to send,
never a fallback to the legacy `llm_budget_reservations` path. Operation, reservation and claim ids
are derived from the request fingerprint, so a replay presents the same economic key and the routine
returns its prior receipt. The Python request fingerprint is carried on every receipt unchanged; the
routine's own SQL-native hash guards operation replay inside it and is never compared to it.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final, Literal, Protocol

from sbam_api.llm_admission.finance_ports import DispatchRequest

from sbam_workers.llm.admission_adapter import (
    AdmissionReceipt,
    AdmissionStatus,
    ClaimReceipt,
    ClaimStatus,
    Preparation,
    PreparationStatus,
    ProviderCompletion,
    PublicationReceipt,
    PublicationStatus,
    SavedCompletion,
)

BACKEND: Final = "FINANCIAL"
CLAIM_TTL: Final = timedelta(seconds=30)  # the adapter requires 0 < ttl <= 60s
_NAMESPACE: Final = uuid.UUID("5a1f7c0e-2b6d-4c55-9f0e-3d8a6b1c4e72")


class FinanceRefused(Exception):  # noqa: N818 - the routine's one opaque refusal
    """`bam_finance.*_v1` refused (ERRCODE 28000, "finance authority unavailable").

    The executor maps exactly that SQLSTATE to this; every other failure propagates unchanged and
    the gateway treats it as unknown. Which check failed is never known, so never guessed.
    """


@dataclass(frozen=True, slots=True)
class Hold:
    currency: str
    amount: Decimal


HoldPolicy = Callable[[DispatchRequest], Hold]  # what to hold for this request (business rule)


@dataclass(frozen=True, slots=True)
class ReserveCall:
    """Positional order == `reserve_v1(acct, ccy, reservation, dispatch, amount, op, rev)`."""

    account_id: uuid.UUID
    currency: str
    reservation_id: uuid.UUID
    dispatch_id: uuid.UUID
    amount: Decimal
    operation_id: uuid.UUID
    expected_revision: int


@dataclass(frozen=True, slots=True)
class TransitionCall:
    """Positional order == `transition_v1(account, currency, reservation, op, res_rev, budget_rev,
    kind, claim)`."""

    account_id: uuid.UUID
    currency: str
    reservation_id: uuid.UUID
    operation_id: uuid.UUID
    expected_reservation_revision: int
    expected_budget_revision: int
    kind: Literal["CLAIM", "UNCERTAIN", "CANCEL"]
    claim_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class PublishCall:
    """Terminal settlement of a claimed reservation (no routine exists yet: RED, not built)."""

    account_id: uuid.UUID
    currency: str
    reservation_id: uuid.UUID
    operation_id: uuid.UUID
    claim_id: uuid.UUID
    result_sha256: str


@dataclass(frozen=True, slots=True)
class RoutineResult:
    outcome: Literal["applied", "replay"]
    reservation_id: uuid.UUID
    reservation_revision: int
    budget_revision: int


@dataclass(frozen=True, slots=True)
class FinanceState:
    budget_revision: int
    reservation_revision: int | None = None
    reservation_state: str | None = None  # HELD, CLAIMED, UNCERTAIN, RELEASED
    claim_id: uuid.UUID | None = None


class FinanceExecutor[T](Protocol):
    """The finance-principal boundary. Raises `FinanceRefused` on the routine's opaque refusal.

    Each call is one short SQL-only transaction on a clean finance session (F1, F2); no provider
    call ever happens through it.
    """

    async def state(
        self, account_id: uuid.UUID, currency: str, reservation_id: uuid.UUID
    ) -> FinanceState: ...

    async def saved(self, request: DispatchRequest) -> SavedCompletion[T] | None: ...

    async def reserve(self, call: ReserveCall) -> RoutineResult: ...

    async def transition(self, call: TransitionCall) -> RoutineResult: ...

    async def publish(
        self, call: PublishCall, completion: ProviderCompletion[T]
    ) -> RoutineResult: ...


class FinanceGateway[T]:
    def __init__(
        self,
        executor: FinanceExecutor[T],
        hold_policy: HoldPolicy,
        *,
        clock: Callable[[], datetime],
        claim_ttl: timedelta = CLAIM_TTL,
    ) -> None:
        if not timedelta(0) < claim_ttl <= timedelta(seconds=60):
            raise ValueError("claim ttl must be within (0, 60s]")
        self.executor, self.hold_policy, self.clock, self.claim_ttl = (
            executor,
            hold_policy,
            clock,
            claim_ttl,
        )

    # -- identity: derived from the request, so a replay is the same economic key --------------
    @staticmethod
    def _id(request: DispatchRequest, label: str) -> uuid.UUID:
        return uuid.uuid5(_NAMESPACE, f"{request.fingerprint()}|{label}")

    def _reservation_id(self, request: DispatchRequest) -> uuid.UUID:
        return self._id(request, "reservation")

    def _claim_id(self, request: DispatchRequest) -> uuid.UUID:
        return self._id(request, "claim")

    @staticmethod
    def _account(request: DispatchRequest) -> uuid.UUID:
        return request.price.financial_account_id

    async def _state(self, request: DispatchRequest, currency: str) -> FinanceState:
        return await self.executor.state(
            self._account(request), currency, self._reservation_id(request)
        )

    # -- AdmissionGateway ------------------------------------------------------------------------
    async def prepare(self, request: DispatchRequest) -> Preparation[T]:
        fp, gen = request.fingerprint(), request.mode_generation
        try:
            saved = await self.executor.saved(request)
            if saved is not None:
                return Preparation(fp, gen, BACKEND, PreparationStatus.REPLAY, saved)
            state = await self._state(request, self.hold_policy(request).currency)
        except FinanceRefused:
            return Preparation(fp, gen, BACKEND, PreparationStatus.DENIED)
        except Exception:
            return Preparation(fp, gen, BACKEND, PreparationStatus.UNCERTAIN)
        match state.reservation_state:
            case None | "HELD":
                status = PreparationStatus.READY
            case "RELEASED":
                status = PreparationStatus.DENIED
            case _:  # CLAIMED / UNCERTAIN / anything else: bytes may have been sent
                status = PreparationStatus.UNCERTAIN
        return Preparation(fp, gen, BACKEND, status)

    async def admit(self, request: DispatchRequest) -> AdmissionReceipt:
        fp = request.fingerprint()
        try:
            hold = self.hold_policy(request)
            state = await self._state(request, hold.currency)
            result = await self.executor.reserve(
                ReserveCall(
                    self._account(request),
                    hold.currency,
                    self._reservation_id(request),
                    request.dispatch_id,
                    hold.amount,
                    self._id(request, "admit"),
                    state.budget_revision,
                )
            )
        except FinanceRefused:
            return AdmissionReceipt(fp, AdmissionStatus.DENIED, None)
        except Exception:
            return AdmissionReceipt(fp, AdmissionStatus.UNKNOWN, None)
        if result.reservation_id != self._reservation_id(request):
            return AdmissionReceipt(fp, AdmissionStatus.UNKNOWN, None)
        return AdmissionReceipt(fp, AdmissionStatus.COMMITTED, result.reservation_id)

    async def claim(self, request: DispatchRequest, admission: AdmissionReceipt) -> ClaimReceipt:
        fp = request.fingerprint()
        if (
            admission.request_fingerprint != fp
            or admission.status is not AdmissionStatus.COMMITTED
            or admission.reservation_id != self._reservation_id(request)
        ):
            return ClaimReceipt(fp, ClaimStatus.DENIED)  # not this request's admitted reservation
        try:
            currency = self.hold_policy(request).currency
            state = await self._state(request, currency)
            if state.reservation_state in ("CLAIMED", "UNCERTAIN"):
                return ClaimReceipt(fp, ClaimStatus.REPLAY)  # already claimed: never a fresh claim
            if state.reservation_state != "HELD" or state.reservation_revision is None:
                return ClaimReceipt(fp, ClaimStatus.DENIED)
            try:
                result = await self.executor.transition(
                    TransitionCall(
                        self._account(request),
                        currency,
                        admission.reservation_id,
                        self._id(request, "claim-op"),
                        state.reservation_revision,
                        state.budget_revision,
                        "CLAIM",
                        self._claim_id(request),
                    )
                )
            except FinanceRefused:
                await self.release(request)
                return ClaimReceipt(fp, ClaimStatus.DENIED)
        except Exception:
            return ClaimReceipt(fp, ClaimStatus.UNKNOWN)
        if result.outcome == "replay":
            return ClaimReceipt(fp, ClaimStatus.REPLAY)
        issued = self.clock()
        return ClaimReceipt(
            fp,
            ClaimStatus.WON,
            self._claim_id(request),
            issued,
            issued + self.claim_ttl,
            admission.reservation_id,
        )

    async def release(self, request: DispatchRequest) -> bool:
        """Best-effort HELD->RELEASED, for a caller that stops at admission (no claim, no publish)
        or a refused claim leaving an unclaimed hold (see `claim`). Never raises: the caller runs
        this after its own send/claim attempt and must not have that outcome masked. True = released
        or already not HELD (nothing to do); False = could not release — the hold stays (fail
        closed; a known, named limitation, see module docstring: no hold expiry, reconciled later).

        Currency is always derived from `hold_policy`, never taken from the caller, so nothing can
        release against a different currency than the hold itself. One bounded retry against a
        freshly re-read budget revision (the "revision-race" named limitation): the CANCEL operation
        id is distinct per attempt, so a retry is never mistaken for a replay of the first one."""
        currency = self.hold_policy(request).currency
        for label in ("cancel-op", "cancel-op-retry"):
            try:
                state = await self._state(request, currency)
                if state.reservation_state != "HELD" or state.reservation_revision is None:
                    return True
                await self.executor.transition(
                    TransitionCall(
                        self._account(request),
                        currency,
                        self._reservation_id(request),
                        self._id(request, label),
                        state.reservation_revision,
                        state.budget_revision,
                        "CANCEL",
                        None,
                    )
                )
                return True
            except FinanceRefused:
                continue  # budget revision likely moved under us; re-read and retry once
            except Exception:
                return False
        return False

    async def publish(
        self, request: DispatchRequest, claim: ClaimReceipt, completion: ProviderCompletion[T]
    ) -> PublicationReceipt:
        fp, sha = request.fingerprint(), completion.saved.result_sha256
        if (
            claim.status is not ClaimStatus.WON
            or claim.request_fingerprint != fp
            or claim.claim_id != self._claim_id(request)
            or claim.reservation_id != self._reservation_id(request)
        ):
            return PublicationReceipt(fp, sha, PublicationStatus.DENIED)
        try:
            await self.executor.publish(
                PublishCall(
                    self._account(request),
                    self.hold_policy(request).currency,
                    claim.reservation_id,
                    self._id(request, "publish-op"),
                    claim.claim_id,
                    sha,
                ),
                completion,
            )
        except FinanceRefused:
            return PublicationReceipt(fp, sha, PublicationStatus.DENIED)
        # Any other failure propagates: the adapter then records the claim UNCERTAIN, so the
        # reservation stays held for reconciliation instead of silently looking unsettled.
        return PublicationReceipt(fp, sha, PublicationStatus.COMMITTED)

    async def uncertain(self, request: DispatchRequest, claim: ClaimReceipt, reason: str) -> None:
        if claim.claim_id != self._claim_id(request) or claim.reservation_id is None:
            raise ValueError("uncertainty must name this request's own claim")
        currency = self.hold_policy(request).currency
        state = await self._state(request, currency)
        if state.reservation_state == "UNCERTAIN":
            return  # already durable; idempotent
        if state.reservation_state != "CLAIMED" or state.reservation_revision is None:
            raise ValueError("only a claimed reservation can become uncertain")
        await self.executor.transition(
            TransitionCall(
                self._account(request),
                currency,
                claim.reservation_id,
                self._id(request, "uncertain-op"),
                state.reservation_revision,
                state.budget_revision,
                "UNCERTAIN",
                claim.claim_id,
            )
        )
