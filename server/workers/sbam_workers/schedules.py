"""Create-or-converge for a Temporal Schedule: the one place that decides what a worker's startup
does about a schedule that already exists, and the two schedule shapes every recurring worker job
uses (`interval_schedule`, `daily_schedule`)."""

from datetime import timedelta

from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAlreadyRunningError,
    ScheduleCalendarSpec,
    ScheduleIntervalSpec,
    ScheduleOverlapPolicy,
    SchedulePolicy,
    ScheduleRange,
    ScheduleSpec,
    ScheduleUpdate,
    ScheduleUpdateInput,
)


def interval_schedule(
    workflow: str,
    schedule_id: str,
    task_queue: str,
    every: timedelta,
    *,
    catchup_window: timedelta = timedelta(minutes=5),
) -> Schedule:
    """A Schedule that starts `workflow` every `every` (a relay draining a queue). A slow run is
    never doubled; after an outage, one run replays, not a backlog."""
    return Schedule(
        action=ScheduleActionStartWorkflow(workflow, id=schedule_id, task_queue=task_queue),
        spec=ScheduleSpec(intervals=[ScheduleIntervalSpec(every=every)]),
        policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP, catchup_window=catchup_window),
    )


def daily_schedule(
    workflow: str,
    schedule_id: str,
    task_queue: str,
    hour_utc: int,
    *,
    minute_utc: int = 0,
    catchup_window: timedelta = timedelta(days=1),
) -> Schedule:
    """A Schedule that starts `workflow` once a day at `hour_utc:minute_utc` UTC (a sweep). A slow
    run is never doubled; after an outage, one run replays, not a backlog."""
    return Schedule(
        action=ScheduleActionStartWorkflow(workflow, id=schedule_id, task_queue=task_queue),
        spec=ScheduleSpec(
            calendars=[
                ScheduleCalendarSpec(
                    hour=[ScheduleRange(hour_utc)], minute=[ScheduleRange(minute_utc)]
                )
            ]
        ),
        policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP, catchup_window=catchup_window),
    )


async def ensure_schedule(client: Client, schedule_id: str, wanted: Schedule) -> bool:
    """Create the schedule, or bring an existing one back to `wanted`. Idempotent: every worker of
    the queue calls it on start. Only the action, spec and policy are overwritten, so an operator's
    pause (the schedule's state) is kept. Returns True when it created the schedule."""
    try:
        await client.create_schedule(schedule_id, wanted)
    except ScheduleAlreadyRunningError:

        def converge(current: ScheduleUpdateInput) -> ScheduleUpdate:
            schedule = current.description.schedule
            schedule.action = wanted.action
            schedule.spec = wanted.spec
            schedule.policy = wanted.policy
            return ScheduleUpdate(schedule=schedule)

        await client.get_schedule_handle(schedule_id).update(converge)
        return False
    return True
