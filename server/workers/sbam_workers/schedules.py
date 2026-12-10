"""Create-or-converge for a Temporal Schedule: the one place that decides what a worker's startup
does about a schedule that already exists."""

from temporalio.client import (
    Client,
    Schedule,
    ScheduleAlreadyRunningError,
    ScheduleUpdate,
    ScheduleUpdateInput,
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
