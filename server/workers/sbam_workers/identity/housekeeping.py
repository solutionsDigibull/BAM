"""`SweepIdentityHousekeeping` (audit R19): expire stale invitations and hard-delete retained mail.

A Temporal Schedule starts it daily at 03:30 UTC (created by the identity worker on start). The
workflow hands `workflow.now()` to the activity, so a retry judges the same moment. Both jobs run
per tenant through `run_per_tenant`, so each tenant's own principal does its own rows only.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from temporalio import activity, workflow
from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAlreadyRunningError,
    ScheduleCalendarSpec,
    ScheduleOverlapPolicy,
    SchedulePolicy,
    ScheduleRange,
    ScheduleSpec,
    ScheduleUpdate,
    ScheduleUpdateInput,
)
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError

with workflow.unsafe.imports_passed_through():
    from uuid import UUID

    from sbam_api.db.platform_jobs import run_per_tenant
    from sbam_api.email.repositories.outbox_retention import purge_finished
    from sbam_api.invitations.service import expire_due
    from sbam_contracts.runs import TaskQueue
    from sqlalchemy.orm import Session

    from sbam_workers import mirror
    from sbam_workers.registry import activity_for, startup_for, workflow_for
    from sbam_workers.settings import WorkerSettings

SWEEP_WORKFLOW = "SweepIdentityHousekeeping"
SWEEP_SCHEDULE_ID = "sweep-identity-housekeeping"
SWEEP_HOUR_UTC = 3
SWEEP_MINUTE = 30
log = logging.getLogger("sbam_workers.identity_housekeeping")


@dataclass
class HousekeepingResult:
    invitations_expired: int = 0
    outbox_purged: int = 0


def _add(a: HousekeepingResult, b: HousekeepingResult) -> HousekeepingResult:
    return HousekeepingResult(
        a.invitations_expired + b.invitations_expired, a.outbox_purged + b.outbox_purged
    )


@activity_for(TaskQueue.INGEST)
@activity.defn(name="sweep_identity_housekeeping")
def sweep(as_of: datetime) -> HousekeepingResult:
    settings = WorkerSettings()  # type: ignore[call-arg]  # values from the env
    delivered, failed = (
        settings.sbam_outbox_retention_days,
        settings.sbam_outbox_failed_retention_days,
    )
    if settings.db_routing == "on":
        # Routing ON: a JOB principal may not write tenant-authority tables, so the cross-tenant
        # duty runs through the two reviewed platform routines. No fallback to the legacy path.
        from sbam_api.db.platform_access import PlatformJobs

        if settings.platform_jobs_config is None:
            raise ApplicationError("platform jobs not configured", type="PlatformUnavailable")
        platform = PlatformJobs.from_config(settings.platform_jobs_config)
        try:
            return HousekeepingResult(
                invitations_expired=platform.expire_invitations(as_of),
                outbox_purged=platform.purge_email_outbox(as_of, delivered, failed),
            )
        finally:
            platform.close()

    def work(tenant: UUID | None, session: Session) -> HousekeepingResult:
        return HousekeepingResult(
            invitations_expired=expire_due(session, as_of),
            outbox_purged=purge_finished(session, as_of, delivered, failed),
        )

    return run_per_tenant(
        mirror.sessions(), "identity housekeeping", work, _add, HousekeepingResult()
    )


@workflow_for(TaskQueue.INGEST)
@workflow.defn(name=SWEEP_WORKFLOW)
class SweepIdentityHousekeeping:
    @workflow.run
    async def run(self) -> HousekeepingResult:
        result: HousekeepingResult = await workflow.execute_activity(
            sweep,
            workflow.now(),
            start_to_close_timeout=timedelta(minutes=10),
            retry_policy=RetryPolicy(
                initial_interval=timedelta(seconds=5),
                backoff_coefficient=2.0,
                maximum_interval=timedelta(minutes=5),
                maximum_attempts=3,
            ),
        )
        return result


def sweep_schedule() -> Schedule:
    return Schedule(
        action=ScheduleActionStartWorkflow(
            SWEEP_WORKFLOW, id=SWEEP_SCHEDULE_ID, task_queue=TaskQueue.INGEST.value
        ),
        spec=ScheduleSpec(
            calendars=[
                ScheduleCalendarSpec(
                    hour=[ScheduleRange(SWEEP_HOUR_UTC)], minute=[ScheduleRange(SWEEP_MINUTE)]
                )
            ]
        ),
        policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP, catchup_window=timedelta(days=1)),
    )


@startup_for(TaskQueue.INGEST)
async def ensure_sweep_schedule(client: Client) -> None:
    """Create the schedule, or bring an existing one back to this definition (idempotent)."""
    wanted = sweep_schedule()
    try:
        await client.create_schedule(SWEEP_SCHEDULE_ID, wanted)
        log.info("created schedule %s", SWEEP_SCHEDULE_ID)
    except ScheduleAlreadyRunningError:

        def converge(current: ScheduleUpdateInput) -> ScheduleUpdate:
            schedule = current.description.schedule
            schedule.action = wanted.action
            schedule.spec = wanted.spec
            schedule.policy = wanted.policy
            return ScheduleUpdate(schedule=schedule)

        await client.get_schedule_handle(SWEEP_SCHEDULE_ID).update(converge)
