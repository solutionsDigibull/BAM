# ruff: noqa: E501
"""`RelayNotificationIntents` (C4a): fan job-appended notification intents out to the project's current members.

Per bound tenant, as that tenant's PRIVATE principal (`run_private_relay`): the intents a fenced job activity appended to
`notification_outbox` become one `notifications` row per current active member, exactly once, and are marked dispatched in
the same transaction. Contract: docs/security/phase-c4-private-notification-authority-contract.md. Does nothing unless
routing is ON (the PRIVATE principals exist only there); one failing tenant never stops the others.
"""

import logging
from datetime import datetime, timedelta
from functools import partial

from temporalio import activity, workflow
from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleIntervalSpec,
    ScheduleOverlapPolicy,
    SchedulePolicy,
    ScheduleSpec,
)
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from pydantic import BaseModel
    from sbam_api.core.private_relay import run_private_relay
    from sbam_api.db.routing import RoutedSessions
    from sbam_api.notifications.relay import dispatch
    from sbam_contracts.runs import TaskQueue

    from sbam_workers import mirror
    from sbam_workers.registry import activity_for, startup_for, workflow_for
    from sbam_workers.schedules import ensure_schedule

RELAY_WORKFLOW = "RelayNotificationIntents"
RELAY_SCHEDULE_ID = "relay-notification-intents"
RELAY_EVERY = timedelta(seconds=30)
log = logging.getLogger("sbam_workers.notify_relay.intent_relay")


class IntentRelayResult(BaseModel):
    intents: int = 0
    notifications: int = 0
    refused: int = 0
    failed_tenants: int = 0
    skipped: str | None = None


@activity_for(TaskQueue.INGEST)
@activity.defn(name="relay_notification_intents")
def relay_notification_intents(
    as_of: datetime,
) -> IntentRelayResult:
    sessions = mirror.sessions()
    if not isinstance(sessions, RoutedSessions):
        log.info(
            "notification intents not relayed: requires DB_ROUTING=on (tenant PRIVATE principals)"
        )
        return IntentRelayResult(skipped="routing off")
    total, failed = IntentRelayResult(), 0
    for (
        tenant
    ) in sessions.job_tenants():  # the tenants with a bound principal; one PRIVATE session each
        try:
            done = run_private_relay(sessions, tenant, partial(dispatch, tenant_id=tenant))
            total.intents += done.intents
            total.notifications += done.notifications
            total.refused += done.refused
        except Exception as exc:  # one tenant never stops the others; no detail is logged
            failed += 1
            log.warning("notification relay tenant failed", extra={"exc_type": type(exc).__name__})
    total.failed_tenants = failed
    return total


@workflow_for(TaskQueue.INGEST)
@workflow.defn(name=RELAY_WORKFLOW)
class RelayNotificationIntents:
    @workflow.run
    async def run(self) -> IntentRelayResult:
        result: IntentRelayResult = await workflow.execute_activity(
            relay_notification_intents,
            workflow.now(),
            start_to_close_timeout=timedelta(minutes=2),
            retry_policy=RetryPolicy(maximum_attempts=2, initial_interval=timedelta(seconds=5)),
        )
        return result


def relay_schedule() -> Schedule:
    return Schedule(
        action=ScheduleActionStartWorkflow(
            RELAY_WORKFLOW, id=RELAY_SCHEDULE_ID, task_queue=TaskQueue.INGEST.value
        ),
        spec=ScheduleSpec(intervals=[ScheduleIntervalSpec(every=RELAY_EVERY)]),
        policy=SchedulePolicy(
            overlap=ScheduleOverlapPolicy.SKIP, catchup_window=timedelta(minutes=5)
        ),
    )


@startup_for(TaskQueue.INGEST)
async def ensure_notification_relay_schedule(client: Client) -> None:
    if await ensure_schedule(client, RELAY_SCHEDULE_ID, relay_schedule()):
        log.info("created schedule %s (every %s)", RELAY_SCHEDULE_ID, RELAY_EVERY)
