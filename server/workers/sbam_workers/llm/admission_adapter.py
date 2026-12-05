"""Disabled one-attempt FINANCIAL transport coordinator; no caller wiring or SQL grants.

Only an independently reviewed gateway may issue COMMITTED admission and fresh WON claim
receipts after the joined authority/finance transaction commits. Protocol values alone are
not authority. No default gateway, backend fallback, claim retry, refund or direct SDK.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol

from sbam_api.financial_reservations.exposure import _hash, _instant, _revision
from sbam_api.llm_admission.finance_ports import DispatchRequest
from sbam_api.metering.identity import Observation, _uuid


class AdmissionUnavailableError(RuntimeError):
    """Fixed refusal: uncertain gateway/commit state is never permission to send."""


class DispatchUncertainError(RuntimeError):
    """Claimed effects may exist; persistence acknowledgement is separately explicit."""

    def __init__(self, message: str, *, uncertainty_recorded: bool | None = None) -> None:
        super().__init__(message)
        self.uncertainty_recorded = uncertainty_recorded


class PreparationStatus(StrEnum):
    READY = "READY"
    REPLAY = "REPLAY"
    DENIED = "DENIED"
    UNCERTAIN = "UNCERTAIN"


class AdmissionStatus(StrEnum):
    COMMITTED = "COMMITTED"
    DENIED = "DENIED"
    UNKNOWN = "UNKNOWN"


class ClaimStatus(StrEnum):
    WON = "WON"
    REPLAY = "REPLAY"
    DENIED = "DENIED"
    UNKNOWN = "UNKNOWN"


class PublicationStatus(StrEnum):
    COMMITTED = "COMMITTED"
    DENIED = "DENIED"
    UNKNOWN = "UNKNOWN"


class OutcomeStatus(StrEnum):
    COMPLETED = "COMPLETED"
    REPLAY = "REPLAY"
    DENIED = "DENIED"
    UNCERTAIN = "UNCERTAIN"


@dataclass(frozen=True, slots=True)
class SavedCompletion[T]:
    value: T
    result_sha256: str

    def __post_init__(self) -> None:
        _hash(self.result_sha256)


@dataclass(frozen=True, slots=True)
class Preparation[T]:
    request_fingerprint: str
    mode_generation: int
    backend: str
    status: PreparationStatus
    saved: SavedCompletion[T] | None = None

    def __post_init__(self) -> None:
        _hash(self.request_fingerprint)
        _revision(self.mode_generation)
        if self.backend not in ("LEGACY", "FINANCIAL") or not isinstance(
            self.status, PreparationStatus
        ):
            raise ValueError("retained explicit backend and preparation status required")
        if (self.status is PreparationStatus.REPLAY) != isinstance(self.saved, SavedCompletion):
            raise ValueError("replay must contain a currently authorized retained result")


@dataclass(frozen=True, slots=True)
class AdmissionReceipt:
    request_fingerprint: str
    status: AdmissionStatus
    reservation_id: uuid.UUID | None

    def __post_init__(self) -> None:
        _hash(self.request_fingerprint)
        if not isinstance(self.status, AdmissionStatus):
            raise ValueError("explicit admission commit outcome required")
        if self.status is AdmissionStatus.COMMITTED:
            if self.reservation_id is None:
                raise ValueError("committed admission requires a reservation identity")
            _uuid(self.reservation_id)
        elif self.reservation_id is not None:
            raise ValueError("uncommitted admission cannot confer a reservation")


@dataclass(frozen=True, slots=True)
class ClaimReceipt:
    request_fingerprint: str
    status: ClaimStatus
    claim_id: uuid.UUID | None = None
    issued_at: datetime | None = None
    valid_until: datetime | None = None
    reservation_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        _hash(self.request_fingerprint)
        if not isinstance(self.status, ClaimStatus):
            raise ValueError("explicit claim outcome required")
        if self.status is ClaimStatus.WON:
            if self.claim_id is None or self.issued_at is None or self.valid_until is None:
                raise ValueError("fresh claim identity and clock required")
            _uuid(self.claim_id)
            if self.reservation_id is None:
                raise ValueError("fresh claim must bind the exact admitted reservation")
            _uuid(self.reservation_id)
            issued, until = _instant(self.issued_at), _instant(self.valid_until)
            if not issued < until <= issued + timedelta(seconds=60):
                raise ValueError("bounded fresh committed claim receipt required")
            object.__setattr__(self, "issued_at", issued)
            object.__setattr__(self, "valid_until", until)
        elif any(
            v is not None
            for v in (self.claim_id, self.issued_at, self.valid_until, self.reservation_id)
        ):
            raise ValueError("replay/refusal/unknown cannot carry a fresh send capability")


@dataclass(frozen=True, slots=True)
class ProviderCompletion[T]:
    saved: SavedCompletion[T]
    observation: Observation | None

    def __post_init__(self) -> None:
        if not isinstance(self.saved, SavedCompletion) or (
            self.observation is not None and not isinstance(self.observation, Observation)
        ):
            raise ValueError("typed response and original observation or explicit unknown required")


@dataclass(frozen=True, slots=True)
class PublicationReceipt:
    request_fingerprint: str
    result_sha256: str
    status: PublicationStatus

    def __post_init__(self) -> None:
        _hash(self.request_fingerprint)
        _hash(self.result_sha256)
        if not isinstance(self.status, PublicationStatus):
            raise ValueError("explicit publication commit outcome required")


@dataclass(frozen=True, slots=True)
class AdapterOutcome[T]:
    status: OutcomeStatus
    saved: SavedCompletion[T] | None = None


class AdmissionGateway[T](Protocol):
    """Trusted server interface, no raw SQL Session/credentials exported to the worker.

    Every operation revalidates immutable content and current authority. prepare(REPLAY)
    authorizes reading the saved result now. claim returns WON only for this transaction's
    fresh commit winner, never for a read/retry of an already committed claim. publish is a
    NEW guarded current-authority transaction; recording usage is not terminal settlement.
    Gateway implementations own durable dedup, same-UoW SQL, audit/outbox and unknown commit.
    """

    async def prepare(self, request: DispatchRequest) -> Preparation[T]: ...

    async def admit(self, request: DispatchRequest) -> AdmissionReceipt: ...

    async def claim(
        self, request: DispatchRequest, admission: AdmissionReceipt
    ) -> ClaimReceipt: ...

    async def publish(
        self, request: DispatchRequest, claim: ClaimReceipt, completion: ProviderCompletion[T]
    ) -> PublicationReceipt: ...

    async def uncertain(
        self, request: DispatchRequest, claim: ClaimReceipt, reason: str
    ) -> None: ...


async def _gateway_call[T](operation: Callable[[], Awaitable[T]]) -> T:
    failed = False
    try:
        return await operation()
    except Exception:
        failed = True
    if failed:
        # Raised outside the handler: no private gateway error survives in __context__.
        raise AdmissionUnavailableError("gateway outcome unknown; no send or backend fallback")
    raise AssertionError("unreachable")


class WorkerAdmissionAdapter[T]:
    """Single-use local coordinator. Durable uniqueness is the gateway's transaction/CAS.

    A new adapter may recover only through prepare/claim; it cannot reuse an old WON receipt.
    An already claimed request with a lost ACK stays uncertain even if no bytes were sent.
    """

    def __init__(self, gateway: AdmissionGateway[T], *, clock: Callable[[], datetime]) -> None:
        self.gateway, self.clock = gateway, clock
        self._used = False
        self._last: datetime | None = None

    def _now(self) -> datetime:
        instant = _instant(self.clock())
        if self._last is not None and instant < self._last:
            raise AdmissionUnavailableError("worker admission clock regressed")
        self._last = instant
        return instant

    @staticmethod
    def _binding(request: DispatchRequest, fingerprint: str) -> None:
        if fingerprint != request.fingerprint():
            raise AdmissionUnavailableError("gateway receipt does not bind original request")

    async def _uncertain(self, request: DispatchRequest, claim: ClaimReceipt, reason: str) -> bool:
        try:
            await self.gateway.uncertain(request, claim, reason)
        except Exception:
            return False
        return True

    async def execute(
        self,
        request: DispatchRequest,
        send_bifrost: Callable[[uuid.UUID], Awaitable[ProviderCompletion[T]]],
    ) -> AdapterOutcome[T]:
        if self._used or not isinstance(request, DispatchRequest):
            raise AdmissionUnavailableError("fresh one-use adapter and retained request required")
        self._used = True  # before any await: concurrent calls on this adapter cannot send twice
        self._now()
        preparation = await _gateway_call(lambda: self.gateway.prepare(request))
        if not isinstance(preparation, Preparation):
            raise AdmissionUnavailableError("invalid preparation response")
        self._binding(request, preparation.request_fingerprint)
        self._now()
        if (
            preparation.backend != "FINANCIAL"
            or preparation.mode_generation != request.mode_generation
        ):
            raise AdmissionUnavailableError("retained backend/generation mismatch; no fallback")
        if preparation.status is PreparationStatus.REPLAY:
            return AdapterOutcome(OutcomeStatus.REPLAY, preparation.saved)
        if preparation.status is not PreparationStatus.READY:
            return AdapterOutcome(
                OutcomeStatus.DENIED
                if preparation.status is PreparationStatus.DENIED
                else OutcomeStatus.UNCERTAIN
            )
        admission = await _gateway_call(lambda: self.gateway.admit(request))
        if not isinstance(admission, AdmissionReceipt):
            raise AdmissionUnavailableError("invalid admission response")
        self._binding(request, admission.request_fingerprint)
        self._now()
        if admission.status is not AdmissionStatus.COMMITTED:
            return AdapterOutcome(
                OutcomeStatus.DENIED
                if admission.status is AdmissionStatus.DENIED
                else OutcomeStatus.UNCERTAIN
            )
        claim = await _gateway_call(lambda: self.gateway.claim(request, admission))
        if not isinstance(claim, ClaimReceipt):
            raise AdmissionUnavailableError("invalid claim response")
        self._binding(request, claim.request_fingerprint)
        if claim.status is not ClaimStatus.WON:
            return AdapterOutcome(
                OutcomeStatus.DENIED
                if claim.status is ClaimStatus.DENIED
                else OutcomeStatus.UNCERTAIN
            )
        if claim.reservation_id != admission.reservation_id:
            raise AdmissionUnavailableError("claim does not bind the admitted reservation")
        failed = False
        completion: ProviderCompletion[T] | None = None
        try:
            now = self._now()
            if (
                claim.issued_at is None
                or claim.valid_until is None
                or not claim.issued_at <= now < claim.valid_until
            ):
                raise AdmissionUnavailableError("fresh claim expired or is in the future")
            completion = await send_bifrost(request.dispatch_id)
            if not isinstance(completion, ProviderCompletion) or (
                completion.observation is not None
                and completion.observation.attribution != request.attribution
            ):
                raise AdmissionUnavailableError("provider evidence is not the original attempt")
            self._now()
        except BaseException as primary:
            recorded = await self._uncertain(request, claim, "SEND_OR_EVIDENCE_UNCERTAIN")
            if not isinstance(primary, Exception) or isinstance(primary, asyncio.CancelledError):
                primary.add_note(
                    "claimed exposure retained; uncertainty recording "
                    + ("acknowledged" if recorded else "unknown")
                )
                raise
            failed = True
        if failed:
            raise DispatchUncertainError(
                "claimed provider outcome uncertain; retain exposure and reconcile",
                uncertainty_recorded=recorded,
            )
        if completion is None:
            raise DispatchUncertainError("provider result absent; retain claimed exposure")
        publication_failed = False
        publication: PublicationReceipt | None = None
        try:
            publication = await self.gateway.publish(request, claim, completion)
            if not isinstance(publication, PublicationReceipt):
                raise AdmissionUnavailableError("invalid publication response")
            self._binding(request, publication.request_fingerprint)
            if publication.result_sha256 != completion.saved.result_sha256:
                raise AdmissionUnavailableError("publication receipt changed result identity")
        except BaseException as primary:
            recorded = await self._uncertain(request, claim, "PUBLICATION_UNCERTAIN")
            if not isinstance(primary, Exception) or isinstance(primary, asyncio.CancelledError):
                primary.add_note(
                    "provider effect retained; publication acknowledgement "
                    + ("uncertain-recorded" if recorded else "unknown")
                )
                raise
            publication_failed = True
        if publication_failed:
            raise DispatchUncertainError(
                "provider effect retained; publication outcome unknown",
                uncertainty_recorded=recorded,
            )
        if publication is None:
            raise DispatchUncertainError("publication result absent; retain claimed exposure")
        if publication.status is PublicationStatus.COMMITTED:
            return AdapterOutcome(OutcomeStatus.COMPLETED, completion.saved)
        return AdapterOutcome(
            OutcomeStatus.DENIED
            if publication.status is PublicationStatus.DENIED
            else OutcomeStatus.UNCERTAIN
        )
