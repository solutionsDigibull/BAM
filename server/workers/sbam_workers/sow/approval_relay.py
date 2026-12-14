"""`RelaySowApprovals` (A-03): tell the pipeline about SOW approvals that were saved but not sent.

An approval commits before the pipeline is told (`sbam_api.sow.approve`). If Temporal failed in
between, the version is APPROVED with `signal_sent_at` NULL and the caller was answered 409/503;
most callers approve again, which sends it. This Temporal Schedule (every minute, created by an
LLM-queue worker on start, like the other schedules) sends it for the ones that do not. Versions
younger than a minute are left to their own request. Sending is idempotent: a version that is
already delivered, or whose Workflow exists, is never sent twice.

The workflow is deterministic; it hands `workflow.now()` to the activity so a retry judges the
same moment.
"""

import logging
from datetime import datetime, timedelta

from temporalio import activity, workflow
from temporalio.client import Client, Schedule
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from pydantic import BaseModel
    from sbam_api.db.routing import RoutedSessions
    from sbam_api.sow.approve import redeliver_pending
    from sbam_contracts.runs import TaskQueue

    from sbam_workers import mirror
    from sbam_workers.registry import activity_for, startup_for, workflow_for
    from sbam_workers.schedules import ensure_schedule, interval_schedule

RELAY_WORKFLOW = "RelaySowApprovals"
RELAY_SCHEDULE_ID = "relay-sow-approvals"
RELAY_EVERY = timedelta(minutes=1)
log = logging.getLogger("sbam_workers.sow.approval_relay")


class RelayResult(BaseModel):
    sent: int = 0
    failed: int = 0
    skipped: str | None = None


@activity_for(TaskQueue.LLM)
@activity.defn(name="relay_sow_approvals")
async def relay_sow_approvals(as_of: datetime) -> RelayResult:
    async def get_client() -> Client:  # the worker's own connection, not a new one per run
        return activity.client()

    sessions = mirror.sessions()
    if isinstance(sessions, RoutedSessions):
        # Routing ON: this sweep reads every tenant's approvals through one unrouted session, which a tenant principal
        # cannot do ("tenant-scoped database access requires a verified tenant"), and its writes (signal marker, run
        # mirror) need a fenced per-tenant run. Not migrated yet: the approve request itself delivers the signal and
        # the caller can approve again to resend. Said loudly, never a silent fallback to an unscoped session.
        log.warning("sow approvals not relayed: the routed per-tenant sweep is not implemented (derived_sweep backlog)")
        return RelayResult(skipped="routed sweep not implemented")
    sent, failed = await redeliver_pending(sessions, get_client, as_of)
    if sent or failed:
        log.info("sow approvals relayed: sent=%s failed=%s", sent, failed)
    return RelayResult(sent=sent, failed=failed)


@workflow_for(TaskQueue.LLM)
@workflow.defn(name=RELAY_WORKFLOW)
class RelaySowApprovals:
    @workflow.run
    async def run(self) -> RelayResult:
        result: RelayResult = await workflow.execute_activity(
            relay_sow_approvals,
            workflow.now(),
            start_to_close_timeout=timedelta(minutes=2),
            retry_policy=RetryPolicy(maximum_attempts=2, initial_interval=timedelta(seconds=5)),
        )
        return result  # a project that could not be told is retried by the next tick


def relay_schedule() -> Schedule:
    return interval_schedule(RELAY_WORKFLOW, RELAY_SCHEDULE_ID, TaskQueue.LLM.value, RELAY_EVERY)


@startup_for(TaskQueue.LLM)
async def ensure_relay_schedule(client: Client) -> None:
    """Create the schedule, or bring an existing one back to this definition. Idempotent: every
    LLM worker calls it on start. An operator's pause is kept."""
    wanted = relay_schedule()
    if await ensure_schedule(client, RELAY_SCHEDULE_ID, wanted):
        log.info("created schedule %s (every %s)", RELAY_SCHEDULE_ID, RELAY_EVERY)
