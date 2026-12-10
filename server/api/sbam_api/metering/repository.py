"""Producer-bound finance ingress; caller commits before acknowledgement. No provider I/O."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from sbam_contracts.canonical import sha256_of
from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from sbam_api.core.ids import uuid7
from sbam_api.metering.identity import Attribution, Observation, PhysicalEventKey
from sbam_api.metering.models import (
    MeteringOutbox,
    MeteringProducer,
    UsageConflict,
    UsageObservation,
)


class MeteringSourceError(RuntimeError):
    """Unknown/disabled source, malformed authority or storage integrity failure: do not ACK."""


@dataclass(frozen=True, slots=True)
class IngestResult:
    outcome: Literal["ACCEPTED", "REPLAY", "QUARANTINED"]
    observation_id: uuid.UUID | None
    conflict_id: uuid.UUID | None = None


def _key(row: UsageObservation, incoming: PhysicalEventKey) -> bool:
    return (row.producer_id, row.source_generation, row.external_event_key, row.revision) == (
        incoming.producer_id,
        incoming.source_generation,
        incoming.external_event_key,
        incoming.revision,
    )


class ObservationRepository:
    def __init__(
        self,
        session: Session,
        producer_id: uuid.UUID,
        authority: Callable[[PhysicalEventKey], Attribution | None],
    ) -> None:
        if not isinstance(producer_id, uuid.UUID) or producer_id.int == 0:
            raise MeteringSourceError("authenticated producer binding is required")
        self.session, self.producer_id, self.authority = session, producer_id, authority

    def _values(self, incoming: Observation) -> dict[str, Any]:
        key = incoming.key
        return {
            "id": uuid7(),
            "producer_id": key.producer_id,
            "source_generation": key.source_generation,
            "external_event_key": key.external_event_key,
            "revision": key.revision,
            "identity_digest": key.digest(),
            "fingerprint": incoming.fingerprint(),
            "payload": incoming.canonical_payload(),
        }

    def _insert(
        self, model: type[UsageObservation] | type[UsageConflict], values: dict[str, Any]
    ) -> uuid.UUID | None:
        dialect = self.session.get_bind().dialect.name
        factory = (
            pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
        )
        if factory is None:
            raise MeteringSourceError("unsupported ingestion database")
        return self.session.scalar(
            factory(model).values(**values).on_conflict_do_nothing().returning(model.id)
        )

    def _find(self, key: PhysicalEventKey) -> UsageObservation | None:
        rows = self.session.scalars(
            select(UsageObservation)
            .where(
                or_(
                    UsageObservation.identity_digest == key.digest(),
                    and_(
                        UsageObservation.producer_id == key.producer_id,
                        UsageObservation.source_generation == key.source_generation,
                        UsageObservation.external_event_key == key.external_event_key,
                        UsageObservation.revision == key.revision,
                    ),
                )
            )
            .execution_options(populate_existing=True)
        ).all()
        if len(rows) > 1:
            raise MeteringSourceError("physical identity registry is inconsistent")
        if not rows:
            return None
        row = rows[0]
        if (
            sha256_of(row.payload) != row.fingerprint
            or row.payload.get("key") != row.identity_digest
        ):
            raise MeteringSourceError("stored physical observation integrity failed")
        return row

    def _quarantine(
        self, incoming: Observation, reason: str, accepted: UsageObservation | None
    ) -> IngestResult:
        values = self._values(incoming)
        values.update(
            reason=reason,
            accepted_id=accepted.id if accepted else None,
            claimed_tenant_id=incoming.attribution.tenant_id,
        )
        id = self._insert(UsageConflict, values)
        if id is None:
            key = incoming.key
            original = self.session.scalar(
                select(UsageConflict).where(
                    UsageConflict.producer_id == key.producer_id,
                    UsageConflict.source_generation == key.source_generation,
                    UsageConflict.external_event_key == key.external_event_key,
                    UsageConflict.revision == key.revision,
                    UsageConflict.fingerprint == incoming.fingerprint(),
                    UsageConflict.reason == reason,
                )
            )
            if original is None:
                raise MeteringSourceError("conflict identity is not visible; retry unit of work")
            return IngestResult("QUARANTINED", original.accepted_id, original.id)
        else:
            self.session.add(MeteringOutbox(conflict_id=id, kind="OBSERVATION_QUARANTINED"))
            self.session.flush()
        return IngestResult("QUARANTINED", accepted.id if accepted else None, id)

    def _existing(self, incoming: Observation, row: UsageObservation) -> IngestResult:
        if not _key(row, incoming.key):
            return self._quarantine(incoming, "IDENTITY_COLLISION", row)
        if row.fingerprint == incoming.fingerprint():
            return IngestResult("REPLAY", row.id)
        reason = (
            "ATTRIBUTION_MISMATCH"
            if row.payload.get("attribution") != incoming.canonical_payload()["attribution"]
            else "PAYLOAD_CONFLICT"
        )
        return self._quarantine(incoming, reason, row)

    def ingest(self, incoming: Observation) -> IngestResult:
        if incoming.key.producer_id != self.producer_id:
            raise MeteringSourceError("observation does not match authenticated producer")
        if self.session.new or self.session.dirty or self.session.deleted:
            raise ValueError("ingestion requires a clean dedicated finance session")
        # The authority resolves immutable dispatch/source lineage, not current browser claims.
        # It runs before locking; no RPC/tenant-database scan is allowed under producer locks.
        expected = self.authority(incoming.key)
        if expected is not None and not isinstance(expected, Attribution):
            raise MeteringSourceError("source attribution authority is invalid")
        if self.session.new or self.session.dirty or self.session.deleted:
            raise MeteringSourceError("source attribution lookup must not mutate the transaction")
        producer = self.session.scalar(
            select(MeteringProducer)
            .where(MeteringProducer.id == self.producer_id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        if producer is None or not producer.enabled:
            raise MeteringSourceError("metering source is unavailable")
        existing = self._find(incoming.key)
        if existing is not None:
            return self._existing(incoming, existing)
        if expected is None:
            return self._quarantine(incoming, "ATTRIBUTION_UNKNOWN", None)
        if expected != incoming.attribution:
            return self._quarantine(incoming, "ATTRIBUTION_MISMATCH", None)
        values = self._values(incoming)
        values.update(
            tenant_id=incoming.attribution.tenant_id,
            attempt_id=incoming.attribution.attempt_id,
            source_observed_at=incoming.source_observed_at,
        )
        id = self._insert(UsageObservation, values)
        if id is None:  # A concurrent committed delivery won; new statement gets a fresh snapshot.
            winner = self._find(incoming.key)
            if winner is None:
                raise MeteringSourceError("physical identity is not visible; retry unit of work")
            return self._existing(incoming, winner)
        self.session.add(MeteringOutbox(accepted_id=id, kind="OBSERVATION_ACCEPTED"))
        self.session.flush()
        return IngestResult("ACCEPTED", id)
