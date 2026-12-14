"""Audit R19: outbox retention scrubs finished rows, and the identity housekeeping job is wired."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sbam_api.audit.models import AuditLog
from sbam_api.core.ids import uuid7
from sbam_api.email.models import EmailOutbox
from sbam_api.email.repositories.outbox_retention import purge_finished
from sbam_contracts.email_outbox import EmailKind, OutboxState
from sbam_contracts.runs import TaskQueue
from sbam_workers import registry
from sbam_workers.identity import housekeeping
from sbam_workers.identity.housekeeping import (
    SWEEP_SCHEDULE_ID,
    SWEEP_WORKFLOW,
    HousekeepingResult,
    SweepIdentityHousekeeping,
    ensure_sweep_schedule,
    sweep_schedule,
)
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from temporalio import activity
from temporalio.client import ScheduleAlreadyRunningError, ScheduleOverlapPolicy
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
T1 = uuid.UUID("00000000-0000-4000-8000-0000000000a1")
ADDRESS = "Jane.Doe@acme.example"


def db() -> sessionmaker[Session]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        execution_options={"schema_translate_map": {"sbam": None}},
    )
    EmailOutbox.metadata.create_all(
        engine,
        tables=[EmailOutbox.__table__, AuditLog.__table__],  # type: ignore[list-item]
    )
    return sessionmaker(engine, expire_on_commit=False)


def add(
    factory: sessionmaker[Session], state: OutboxState, age_days: int, hold: bool = False
) -> uuid.UUID:
    with factory() as session:
        row = EmailOutbox(
            tenant_id=T1,
            kind=EmailKind.INVITATION.value,
            to_email=ADDRESS,
            subject="You are invited to Acme",
            template="invitation",
            context={"accept_url": "https://x.example/accept?token=SECRET"},
            rendered_body="body with SECRET",
            state=state.value,
            idempotency_key=f"key-{uuid7()}",
            legal_hold=hold,
        )
        session.add(row)
        session.flush()
        row.updated_at = NOW - timedelta(days=age_days)
        if state is OutboxState.SENT:
            row.sent_at = NOW - timedelta(days=age_days)
        session.commit()
        return row.id


def _ids(factory: sessionmaker[Session]) -> set[uuid.UUID]:
    with factory() as session:
        return set(session.scalars(select(EmailOutbox.id)))


def test_r19_delivered_after_30_days_and_failed_after_90_days_are_hard_deleted() -> None:
    factory = db()
    gone = {
        add(factory, OutboxState.SENT, 31),
        add(factory, OutboxState.SENT, 400),
        add(factory, OutboxState.DEAD, 91),
    }
    kept = {
        add(factory, OutboxState.SENT, 29),  # delivered, inside 30 days
        add(factory, OutboxState.DEAD, 89),  # failed, inside 90 days
        add(factory, OutboxState.DEAD, 40),  # a failure is kept longer than a delivery
    }
    with factory() as session:
        assert purge_finished(session, NOW, 30, 90) == 3
    assert _ids(factory) == kept and not (_ids(factory) & gone)


def test_r19_pending_sending_retrying_and_held_records_are_never_deleted() -> None:
    factory = db()
    protected = {
        add(factory, OutboxState.PENDING, 900),
        add(factory, OutboxState.SENDING, 900),
        add(factory, OutboxState.FAILED, 900),  # still being retried
        add(factory, OutboxState.SENT, 900, hold=True),
        add(factory, OutboxState.DEAD, 900, hold=True),
    }
    with factory() as session:
        assert purge_finished(session, NOW, 1, 1) == 0  # even the shortest legal windows
    assert _ids(factory) == protected


def test_r19_the_evidence_is_a_count_only_audit_row_per_tenant_and_state() -> None:
    factory = db()
    add(factory, OutboxState.SENT, 40)
    add(factory, OutboxState.SENT, 50)
    add(factory, OutboxState.DEAD, 100)
    with factory() as session:
        purge_finished(session, NOW, 30, 90)
    with factory() as session:
        rows = list(
            session.scalars(select(AuditLog).where(AuditLog.action == "EMAIL_OUTBOX_PURGED"))
        )
        assert {(r.tenant_id, r.after["state"], r.after["purged"]) for r in rows if r.after} == {
            (T1, "SENT", 2),
            (T1, "DEAD", 1),
        }
        assert "jane" not in str([r.after for r in rows]).lower()  # no address, no content
    with factory() as session:
        assert purge_finished(session, NOW, 30, 90) == 0  # idempotent


def test_r19_a_period_below_one_day_is_refused() -> None:
    with db()() as session, pytest.raises(ValueError):
        purge_finished(session, NOW, 0, 90)
    with db()() as session, pytest.raises(ValueError):
        purge_finished(session, NOW, 30, 0)


def test_r19_the_workflow_passes_the_tick_time_and_returns_both_counts() -> None:
    seen: list[datetime] = []

    @activity.defn(name="sweep_identity_housekeeping")
    def stand_in(as_of: datetime) -> HousekeepingResult:
        seen.append(as_of)
        return HousekeepingResult(invitations_expired=2, outbox_purged=3)

    async def run() -> HousekeepingResult:
        from concurrent.futures import ThreadPoolExecutor

        async with await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env:
            with ThreadPoolExecutor(1) as pool:
                async with Worker(
                    env.client,
                    task_queue=TaskQueue.INGEST.value,
                    workflows=[SweepIdentityHousekeeping],
                    activities=[stand_in],
                    activity_executor=pool,
                ):
                    out: HousekeepingResult = await env.client.execute_workflow(
                        SWEEP_WORKFLOW,
                        id=f"hk-{uuid.uuid4()}",
                        task_queue=TaskQueue.INGEST.value,
                        result_type=HousekeepingResult,
                    )
                    return out

    result = asyncio.run(run())
    assert (result.invitations_expired, result.outbox_purged) == (2, 3)
    assert len(seen) == 1 and seen[0].tzinfo is not None


def test_r19_the_schedule_is_daily_and_never_overlaps() -> None:
    schedule = sweep_schedule()
    [calendar] = schedule.spec.calendars
    assert [r.start for r in calendar.hour] == [3] and [r.start for r in calendar.minute] == [30]
    assert schedule.policy.overlap is ScheduleOverlapPolicy.SKIP
    action: Any = schedule.action
    assert action.workflow == SWEEP_WORKFLOW and action.task_queue == TaskQueue.INGEST.value


def test_r19_registered_on_the_ingest_queue_only() -> None:
    registry.load_all()
    workflows, activities = registry.collect(TaskQueue.INGEST)
    assert SweepIdentityHousekeeping in workflows and housekeeping.sweep in activities
    for queue in TaskQueue:
        if queue is not TaskQueue.INGEST:
            other_workflows, _ = registry.collect(queue)
            assert SweepIdentityHousekeeping not in other_workflows
    assert ensure_sweep_schedule in registry._STARTUP[TaskQueue.INGEST]


def test_r19_a_second_worker_converges_the_existing_schedule() -> None:
    calls: list[str] = []

    class Handle:
        async def update(self, fn: Any) -> None:
            calls.append("update")

    class Client:
        def __init__(self, exists: bool) -> None:
            self.exists = exists

        async def create_schedule(self, schedule_id: str, schedule: Any) -> None:
            assert schedule_id == SWEEP_SCHEDULE_ID
            if self.exists:
                raise ScheduleAlreadyRunningError()
            calls.append("create")

        def get_schedule_handle(self, schedule_id: str) -> Handle:
            return Handle()

    asyncio.run(ensure_sweep_schedule(Client(exists=False)))  # type: ignore[arg-type]
    asyncio.run(ensure_sweep_schedule(Client(exists=True)))  # type: ignore[arg-type]
    assert calls == ["create", "update"]
