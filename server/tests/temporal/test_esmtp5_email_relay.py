"""E-SMTP.5 `RelayEmailOutbox`: the workflow only calls its activity, the schedule never overlaps,
the relay registers itself on the ingest queue, and an old recorded history still replays.

The drain itself is tested in tests/unit/test_esmtp5_dispatch.py and the activity in
tests/unit/test_esmtp5_relay_activity.py. Time-skipping test server: no Docker (TD §19.3).
"""

import asyncio
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sbam_contracts.runs import TaskQueue
from sbam_workers import registry
from sbam_workers.email_relay import relay
from sbam_workers.email_relay.relay import (
    RELAY_SCHEDULE_ID,
    RELAY_WORKFLOW,
    RelayEmailOutbox,
    RelayResult,
    ensure_relay_schedule,
    relay_schedule,
)
from temporalio import activity
from temporalio.client import ScheduleAlreadyRunningError, ScheduleOverlapPolicy, WorkflowHistory
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Replayer, Worker

HISTORY = Path(__file__).parent / "histories" / "relay_email_outbox.json"


async def run_workflow(stand_in: Any) -> tuple[RelayResult, Any]:
    async with await WorkflowEnvironment.start_time_skipping(
        data_converter=pydantic_data_converter
    ) as env:
        with ThreadPoolExecutor(1) as pool:
            async with Worker(
                env.client,
                task_queue=TaskQueue.INGEST.value,
                workflows=[RelayEmailOutbox],
                activities=[stand_in],
                activity_executor=pool,
            ):
                handle = await env.client.start_workflow(
                    RELAY_WORKFLOW,
                    id=f"relay-{uuid.uuid4()}",
                    task_queue=TaskQueue.INGEST.value,
                    result_type=RelayResult,
                )
                result: RelayResult = await handle.result()
                return result, await handle.fetch_history()


def stand_in_activity(calls: list[int]) -> Any:
    @activity.defn(name="relay_email_outbox")
    def stand_in() -> RelayResult:
        calls.append(1)
        return RelayResult(sent=2, retried=1, dead=0)

    return stand_in


def test_esmtp5_t01_the_workflow_runs_the_activity_once_and_returns_its_result() -> None:
    calls: list[int] = []

    result, _ = asyncio.run(run_workflow(stand_in_activity(calls)))

    assert (result.sent, result.retried, result.dead, result.skipped) == (2, 1, 0, None)
    assert calls == [1]


def test_esmtp5_t02_the_schedule_is_frequent_and_never_overlaps() -> None:
    schedule = relay_schedule()
    [interval] = schedule.spec.intervals
    assert interval.every == timedelta(seconds=30)
    assert schedule.policy.overlap is ScheduleOverlapPolicy.SKIP
    assert schedule.policy.catchup_window is not None
    assert schedule.policy.catchup_window <= timedelta(minutes=10)  # no backlog after an outage
    action: Any = schedule.action
    assert action.workflow == RELAY_WORKFLOW and action.task_queue == TaskQueue.INGEST.value
    assert action.id == RELAY_SCHEDULE_ID


def test_esmtp5_t03_the_relay_registers_itself_on_the_ingest_queue_only() -> None:
    registry.load_all()
    workflows, activities = registry.collect(TaskQueue.INGEST)
    assert RelayEmailOutbox in workflows
    assert relay.relay_email_outbox in activities
    for queue in TaskQueue:
        if queue is not TaskQueue.INGEST:
            other_workflows, other_activities = registry.collect(queue)
            assert RelayEmailOutbox not in other_workflows
            assert relay.relay_email_outbox not in other_activities
    assert ensure_relay_schedule in registry._STARTUP[TaskQueue.INGEST]


def test_esmtp5_t04_starting_a_second_worker_converges_the_existing_schedule() -> None:
    calls: list[str] = []

    class Handle:
        async def update(self, fn: Any) -> None:
            calls.append("update")

    class Client:
        def __init__(self, exists: bool) -> None:
            self.exists = exists

        async def create_schedule(self, schedule_id: str, schedule: Any) -> None:
            assert schedule_id == RELAY_SCHEDULE_ID
            if self.exists:
                raise ScheduleAlreadyRunningError()
            calls.append("create")

        def get_schedule_handle(self, schedule_id: str) -> Handle:
            assert schedule_id == RELAY_SCHEDULE_ID
            return Handle()

    asyncio.run(ensure_relay_schedule(Client(exists=False)))  # type: ignore[arg-type]
    asyncio.run(ensure_relay_schedule(Client(exists=True)))  # type: ignore[arg-type]
    assert calls == ["create", "update"]


def test_esmtp5_t05_the_workflow_replays_from_a_recorded_history() -> None:
    """Determinism guard: a change to RelayEmailOutbox that breaks old histories fails here."""
    history = WorkflowHistory.from_json(
        "relay-email-outbox", json.loads(HISTORY.read_text("utf-8"))
    )
    replayer = Replayer(workflows=[RelayEmailOutbox], data_converter=pydantic_data_converter)
    asyncio.run(replayer.replay_workflow(history))


@pytest.mark.skipif(not os.environ.get("RECORD_HISTORY"), reason="RECORD_HISTORY=1 to re-record")
def test_record_relay_email_outbox_history() -> None:  # pragma: no cover - maintenance helper
    _, history = asyncio.run(run_workflow(stand_in_activity([])))
    HISTORY.parent.mkdir(exist_ok=True)
    HISTORY.write_text(json.dumps(json.loads(history.to_json()), indent=1) + "\n", encoding="utf-8")
