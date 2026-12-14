"""Durable ingestion semantics; PostgreSQL grants/triggers/concurrency have separate tests."""

import uuid
from collections.abc import Iterator
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from sbam_api.db.base import Base
from sbam_api.db.session import make_engine
from sbam_api.identity.models import Tenant
from sbam_api.metering.identity import Attribution, Measurement, Observation, PhysicalEventKey
from sbam_api.metering.models import (
    MeteringOutbox,
    MeteringProducer,
    UsageConflict,
    UsageObservation,
)
from sbam_api.metering.repository import MeteringSourceError, ObservationRepository
from sqlalchemy import Engine, event, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

A, B, PRODUCER, OTHER = (uuid.uuid4() for _ in range(4))
SCOPE = Attribution(A, attempt_id=uuid.uuid4())
FACT = Observation(
    PhysicalEventKey(PRODUCER, "account-lifetime", "request-7"),
    SCOPE,
    (Measurement("tokens.input-v1", "token", Decimal(1000)),),
)


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Engine]:
    engine = make_engine(
        "sqlite:///" + str(tmp_path / "metering.db"), poolclass=NullPool
    ).execution_options(schema_translate_map={"sbam": None})

    @event.listens_for(engine, "connect")
    def foreign_keys(connection: object, _record: object) -> None:
        connection.execute("PRAGMA foreign_keys=ON")  # type: ignore[attr-defined]

    names = (
        "tenants",
        "metering_producers",
        "usage_observations",
        "usage_conflicts",
        "metering_outbox",
    )
    Base.metadata.create_all(engine, tables=[Base.metadata.tables["sbam." + n] for n in names])
    with Session(engine) as s:
        s.add_all([Tenant(id=t, name=str(t), status="ACTIVE", row_version=1) for t in (A, B)])
        s.add_all(
            [
                MeteringProducer(
                    id=p,
                    source_system="provider",
                    account_ref=str(p),
                    stream_name="responses",
                    enabled=True,
                )
                for p in (PRODUCER, OTHER)
            ]
        )
        s.commit()
    yield engine
    engine.dispose()


def repository(session: Session) -> ObservationRepository:
    return ObservationRepository(session, PRODUCER, lambda key: SCOPE)


def count(
    session: Session, model: type[UsageObservation] | type[UsageConflict] | type[MeteringOutbox]
) -> int:
    return int(session.scalar(select(func.count()).select_from(model)) or 0)


def test_ingest_t01_wrapper_callback_replay_has_one_fact_and_event(db: Engine) -> None:
    with Session(db) as s:
        first = repository(s).ingest(FACT)
        s.commit()
        replay = repository(s).ingest(FACT)
        s.commit()
        assert (first.outcome, replay.outcome) == ("ACCEPTED", "REPLAY")
        assert first.observation_id == replay.observation_id
        assert count(s, UsageObservation) == count(s, MeteringOutbox) == 1
        stored = s.get(UsageObservation, first.observation_id)
        assert stored is not None and stored.payload == FACT.canonical_payload()


def test_ingest_t02_same_physical_event_changed_tenant_commits_quarantine(db: Engine) -> None:
    with Session(db) as s:
        accepted = repository(s).ingest(FACT)
        s.commit()
        changed = replace(FACT, attribution=Attribution(B))
        denied = repository(s).ingest(changed)
        s.commit()
        again = repository(s).ingest(changed)
        s.commit()
        assert denied.outcome == again.outcome == "QUARANTINED"
        assert denied.conflict_id == again.conflict_id
        assert denied.observation_id == accepted.observation_id
        assert (count(s, UsageObservation), count(s, UsageConflict), count(s, MeteringOutbox)) == (
            1,
            1,
            2,
        )
        conflict = s.get(UsageConflict, denied.conflict_id)
        assert conflict is not None and conflict.reason == "ATTRIBUTION_MISMATCH"


def test_ingest_t03_first_delivery_cannot_choose_unverified_attribution(db: Engine) -> None:
    with Session(db) as s:
        result = repository(s).ingest(replace(FACT, attribution=Attribution(B)))
        assert result.outcome == "QUARANTINED" and result.observation_id is None
        s.commit()
        assert count(s, UsageObservation) == 0
        assert count(s, UsageConflict) == count(s, MeteringOutbox) == 1


def test_ingest_t04_unknown_mapping_retains_evidence_then_valid_fact(db: Engine) -> None:
    with Session(db) as s:
        result = ObservationRepository(s, PRODUCER, lambda key: None).ingest(FACT)
        s.commit()
        assert result.outcome == "QUARANTINED"
        accepted = repository(s).ingest(FACT)
        s.commit()
        assert accepted.outcome == "ACCEPTED"
        assert count(s, UsageObservation) == count(s, UsageConflict) == 1


def test_ingest_t05_record_and_outbox_rollback_together(db: Engine) -> None:
    with Session(db) as s:
        repository(s).ingest(FACT)
    with Session(db) as s:
        assert count(s, UsageObservation) == count(s, MeteringOutbox) == 0
        ObservationRepository(s, PRODUCER, lambda key: None).ingest(FACT)
    with Session(db) as s:
        assert count(s, UsageConflict) == count(s, MeteringOutbox) == 0


def test_ingest_t06_namespace_revision_and_unknown_quantity_stay_distinct(db: Engine) -> None:
    with Session(db) as s:
        first = repository(s).ingest(FACT)
        s.commit()
        revised = replace(
            FACT,
            key=replace(FACT.key, revision=1),
            measurements=(replace(FACT.measurements[0], quantity=None, quality="UNKNOWN"),),
        )
        other = repository(s).ingest(revised)
        s.commit()
        assert first.observation_id != other.observation_id
        fact = s.get(UsageObservation, other.observation_id)
        assert fact is not None and fact.payload["measurements"][0][2] is None
        # Separate account/source namespaces may independently reuse their event key.
        second = ObservationRepository(s, OTHER, lambda key: SCOPE).ingest(
            replace(FACT, key=replace(FACT.key, producer_id=OTHER))
        )
        s.commit()
        assert second.outcome == "ACCEPTED" and count(s, UsageObservation) == 3


def test_ingest_t07_disabled_or_wrong_authenticated_source_denies(db: Engine) -> None:
    with Session(db) as s:
        with pytest.raises(MeteringSourceError, match="authenticated producer"):
            ObservationRepository(s, OTHER, lambda key: SCOPE).ingest(FACT)
        source = s.get(MeteringProducer, PRODUCER)
        assert source is not None
        source.enabled = False
        s.commit()
        with pytest.raises(MeteringSourceError, match="unavailable"):
            repository(s).ingest(FACT)
        s.rollback()
        assert count(s, UsageObservation) == count(s, MeteringOutbox) == 0


def test_ingest_t08_changed_measurement_never_replaces_accepted_fact(db: Engine) -> None:
    with Session(db) as s:
        first = repository(s).ingest(FACT)
        s.commit()
        altered = replace(
            FACT, measurements=(replace(FACT.measurements[0], quantity=Decimal(2000)),)
        )
        result = repository(s).ingest(altered)
        s.commit()
        assert result.outcome == "QUARANTINED"
        stored = s.get(UsageObservation, first.observation_id)
        assert stored is not None and stored.fingerprint == FACT.fingerprint()
        conflict = s.get(UsageConflict, result.conflict_id)
        assert conflict is not None and conflict.reason == "PAYLOAD_CONFLICT"
