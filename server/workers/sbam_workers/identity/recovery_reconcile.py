"""`ReconcileRecoveryGrants` (backlog item 2, migration 0117): the daily job that revokes
`job_run_grants` orphaned by a recovery-generation bump or deployment rotation mid-flight.

A Temporal Schedule starts it at 06:00 UTC, after the derived-file (04:00) and LLM-derivative
(05:00) sweeps. The workflow is deterministic; the activity does the work
(`sbam_api.identity.recovery_reconcile`), tenant by tenant, same shape as the sibling sweeps.
"""

import logging
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.client import Client, Schedule
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from uuid import UUID

    from sbam_api.db.platform_jobs import run_per_tenant
    from sbam_api.identity.recovery_reconcile import ReconcileResult, reconcile_recovery_grants
    from sbam_contracts.runs import TaskQueue
    from sqlalchemy.orm import Session

    from sbam_workers import mirror
    from sbam_workers.registry import activity_for, startup_for, workflow_for
    from sbam_workers.schedules import daily_schedule, ensure_schedule

RECONCILE_WORKFLOW = "ReconcileRecoveryGrants"
RECONCILE_SCHEDULE_ID = "reconcile-recovery-grants"
RECONCILE_HOUR_UTC = 6
log = logging.getLogger("sbam_workers.recovery_reconcile")


@activity_for(TaskQueue.INGEST)
@activity.defn(name="reconcile_recovery_grants")
def reconcile_grants() -> ReconcileResult:
    correlation = f"recovery-reconcile-{activity.info().workflow_run_id}"

    def work(tenant: UUID | None, session: Session) -> ReconcileResult:
        return reconcile_recovery_grants(session, correlation, tenant)

    return run_per_tenant(
        mirror.sessions(),
        "recovery grant reconcile",
        work,
        lambda a, b: ReconcileResult(revoked=a.revoked + b.revoked),
        ReconcileResult(),
    )


@workflow_for(TaskQueue.INGEST)
@workflow.defn(name=RECONCILE_WORKFLOW)
class ReconcileRecoveryGrants:
    @workflow.run
    async def run(self) -> ReconcileResult:
        result: ReconcileResult = await workflow.execute_activity(
            reconcile_grants,
            start_to_close_timeout=timedelta(minutes=10),
            retry_policy=RetryPolicy(
                initial_interval=timedelta(seconds=5),
                backoff_coefficient=2.0,
                maximum_interval=timedelta(minutes=5),
                maximum_attempts=3,
            ),
        )
        return result


def reconcile_schedule() -> Schedule:
    return daily_schedule(
        RECONCILE_WORKFLOW, RECONCILE_SCHEDULE_ID, TaskQueue.INGEST.value, RECONCILE_HOUR_UTC
    )


@startup_for(TaskQueue.INGEST)
async def ensure_reconcile_schedule(client: Client) -> None:
    """Create the schedule, or bring an existing one back to this definition (idempotent)."""
    wanted = reconcile_schedule()
    if await ensure_schedule(client, RECONCILE_SCHEDULE_ID, wanted):
        log.info("created schedule %s (%02d:00 UTC)", RECONCILE_SCHEDULE_ID, RECONCILE_HOUR_UTC)
