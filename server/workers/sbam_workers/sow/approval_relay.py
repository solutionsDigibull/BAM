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
    from sbam_api.db.routing import RoutedSessions, worker_tenant_scope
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
        # Routing ON: one unrouted session cannot read every tenant's approvals (a tenant
        # principal "requires a verified tenant"), so this sweeps tenant by tenant instead, same
        # as `derived_sweep`'s per-tenant iteration. `worker_tenant_scope` puts the known tenant
        # where `RoutedSessions.__call__` looks for it (`_WORKER_TENANT`, the one contextvar
        # background code has), so `redeliver_pending` and everything it calls (`_pending`,
        # `_claim`, `deliver_approval`, ...) check out that tenant's own JOB principal unchanged --
        # `sow_versions` is RLS-barriered (tenancy/policy_catalog.py _PROJECT_DOMAIN), so the
        # existing cross-tenant query in `_pending` is confined to the one tenant in scope without
        # needing its own tenant filter.
        result = RelayResult()
        first_error: BaseException | None = None
        for tenant_id in sessions.job_tenants():
            try:
                with worker_tenant_scope(tenant_id):
                    sent, failed = await redeliver_pending(sessions, get_client, as_of)
                result.sent += sent
                result.failed += failed
            except Exception as exc:
                # One tenant failing (a closed principal, a locked row) never stops the others;
                # the first error is re-raised below so the run is retried, not reported as a
                # success.
                log.warning(
                    "sow approval relay tenant failed", extra={"exc_type": type(exc).__name__}
                )
                first_error = first_error or exc
        if first_error is not None:
            raise first_error
        if result.sent or result.failed:
            log.info("sow approvals relayed: sent=%s failed=%s", result.sent, result.failed)
        return result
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
