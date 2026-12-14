"""Every worker's `ensure_*_schedule` goes through one helper (`sbam_workers.schedules`). The golden
table below was captured from the code BEFORE that refactor, so it pins each schedule's id, task
queue, spec, overlap and catch-up exactly as the seven-times-copied blocks produced them. The
helper itself must create when absent, converge action/spec/policy when present, keep an
operator's pause, and not swallow errors other than 'already exists'."""

import asyncio
import importlib
import logging
from collections.abc import Callable
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sbam_workers.schedules import ensure_schedule
from temporalio.client import (
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAlreadyRunningError,
    ScheduleCalendarSpec,
    ScheduleIntervalSpec,
    ScheduleOverlapPolicy,
    SchedulePolicy,
    ScheduleRange,
    ScheduleSpec,
    ScheduleState,
)

DAY = 86400


def calendar(hour: int, minute: int = 0) -> dict[str, Any]:
    return {"calendar": (hour, minute)}


# (module, ensure function) -> (schedule id, workflow, task queue, spec, catch-up seconds)
GOLDEN: dict[tuple[str, str], tuple[str, str, str, dict[str, Any], int | None]] = {
    ("ingest.start_waiting", "ensure_start_waiting_schedule"): (
        "start-waiting-ingestions",
        "StartWaitingIngestions",
        "sbam-ingest",
        {"every": 60},
        300,
    ),
    ("sandbox.reaper", "ensure_reap_schedule"): (
        "reap-sandbox-vms",
        "ReapSandboxVms",
        "sbam-test",
        {"every": 300},
        None,
    ),
    ("ingest.cleanup_schedule", "ensure_cleanup_schedule"): (
        "cleanup-abandoned-uploads",
        "CleanupAbandonedUploads",
        "sbam-ingest",
        calendar(3),
        DAY,
    ),
    ("email_relay.relay", "ensure_relay_schedule"): (
        "relay-email-outbox",
        "RelayEmailOutbox",
        "sbam-ingest",
        {"every": 30},
        300,
    ),
    ("ingest.derived_sweep", "ensure_sweep_schedule"): (
        "sweep-derived-files",
        "SweepDerivedFiles",
        "sbam-ingest",
        calendar(4),
        DAY,
    ),
    ("ingest.purge_schedule", "ensure_purge_schedule"): (
        "purge-deleted",
        "PurgeDeleted",
        "sbam-ingest",
        {"cron": "0 2 * * *"},
        DAY,
    ),
    ("llm.derivative_sweep", "ensure_sweep_schedule"): (
        "sweep-llm-derivatives",
        "SweepLlmDerivatives",
        "sbam-llm",
        calendar(5),
        DAY,
    ),
    ("sow.approval_relay", "ensure_relay_schedule"): (
        "relay-sow-approvals",
        "RelaySowApprovals",
        "sbam-llm",
        {"every": 60},
        300,
    ),
    ("identity.housekeeping", "ensure_sweep_schedule"): (
        "sweep-identity-housekeeping",
        "SweepIdentityHousekeeping",
        "sbam-ingest",
        calendar(3, 30),
        DAY,
    ),
    ("identity.idp_sync_relay", "ensure_relay_schedule"): (
        "relay-idp-sync",
        "RelayIdpSync",
        "sbam-ingest",
        {"every": 60},
        300,
    ),
    ("identity.keycloak_events", "ensure_import_schedule"): (
        "import-keycloak-events",
        "ImportKeycloakEvents",
        "sbam-ingest",
        {"every": 300},
        600,
    ),
}


def describe(schedule: Schedule) -> tuple[str, str, str, dict[str, Any], int | None, str]:
    action = schedule.action
    assert isinstance(action, ScheduleActionStartWorkflow)
    spec, policy = schedule.spec, schedule.policy
    if spec.intervals:
        [interval] = spec.intervals
        shape: dict[str, Any] = {"every": int(interval.every.total_seconds())}
    elif spec.calendars:
        [cal] = spec.calendars
        [hour], [minute] = cal.hour, cal.minute
        shape = {"calendar": (hour.start, minute.start)}
    else:
        [cron] = spec.cron_expressions
        shape = {"cron": cron}
    catchup = policy.catchup_window
    return (
        action.id,
        str(action.workflow),
        action.task_queue,
        shape,
        None if catchup is None else int(catchup.total_seconds()),
        policy.overlap.name,
    )


class Handle:
    def __init__(self, client: "FakeClient") -> None:
        self.client = client

    async def update(self, fn: Callable[[Any], Any]) -> None:
        stale = Schedule(
            action=ScheduleActionStartWorkflow("old", id="old", task_queue="old"),
            spec=ScheduleSpec(),
            policy=SchedulePolicy(),
            state=ScheduleState(paused=True, note="operator"),
        )
        update = fn(SimpleNamespace(description=SimpleNamespace(schedule=stale)))
        self.client.updated = update.schedule


class FakeClient:
    def __init__(self, exists: bool, error: Exception | None = None) -> None:
        self.exists, self.error = exists, error
        self.created: tuple[str, Schedule] | None = None
        self.updated: Schedule | None = None
        self.handle_for: str | None = None

    async def create_schedule(self, schedule_id: str, schedule: Schedule) -> None:
        if self.error:
            raise self.error
        if self.exists:
            raise ScheduleAlreadyRunningError()
        self.created = (schedule_id, schedule)

    def get_schedule_handle(self, schedule_id: str) -> Handle:
        self.handle_for = schedule_id
        return Handle(self)


@pytest.mark.parametrize("site", sorted(GOLDEN), ids=lambda s: f"{s[0]}:{s[1]}")
def test_each_site_creates_the_identical_schedule_as_before_the_refactor(
    site: tuple[str, str],
) -> None:
    module, name = site
    ensure = getattr(importlib.import_module(f"sbam_workers.{module}"), name)
    schedule_id, workflow, queue, shape, catchup = GOLDEN[site]
    expected = (schedule_id, workflow, queue, shape, catchup, "SKIP")

    fresh = FakeClient(exists=False)
    asyncio.run(ensure(fresh))
    assert fresh.created is not None and fresh.updated is None
    assert fresh.created[0] == schedule_id
    assert describe(fresh.created[1]) == expected

    existing = FakeClient(exists=True)
    asyncio.run(ensure(existing))
    assert existing.created is None and existing.handle_for == schedule_id
    assert existing.updated is not None
    assert describe(existing.updated) == expected  # converged to the same definition
    assert existing.updated.state.paused is True  # an operator's pause is kept
    assert existing.updated.state.note == "operator"


def wanted_schedule() -> Schedule:
    return Schedule(
        action=ScheduleActionStartWorkflow("W", id="s-1", task_queue="q"),
        spec=ScheduleSpec(cron_expressions=["0 1 * * *"]),
        policy=SchedulePolicy(),
    )


def test_ensure_schedule_reports_whether_it_created() -> None:
    wanted = wanted_schedule()
    assert asyncio.run(ensure_schedule(FakeClient(exists=False), "s-1", wanted)) is True  # type: ignore[arg-type]
    assert asyncio.run(ensure_schedule(FakeClient(exists=True), "s-1", wanted)) is False  # type: ignore[arg-type]


def test_ensure_schedule_does_not_swallow_other_errors() -> None:
    client = FakeClient(exists=False, error=RuntimeError("temporal down"))
    with pytest.raises(RuntimeError, match="temporal down"):
        asyncio.run(ensure_schedule(client, "s-1", wanted_schedule()))  # type: ignore[arg-type]
    assert client.updated is None


# Full definitions of the three identity schedules, written out from the repr of the code BEFORE
# the identity files moved to `ensure_schedule` (the `describe` table above checks the shape; this
# also pins every other field: args, timeouts, retry policy, search attributes, state, offsets).
def _identity_expected() -> dict[tuple[str, str], tuple[Schedule, str]]:
    skip = SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP, catchup_window=timedelta(days=1))

    def every(workflow: str, schedule_id: str, seconds: int, catchup: int) -> Schedule:
        return Schedule(
            action=ScheduleActionStartWorkflow(workflow, id=schedule_id, task_queue="sbam-ingest"),
            spec=ScheduleSpec(intervals=[ScheduleIntervalSpec(every=timedelta(seconds=seconds))]),
            policy=SchedulePolicy(
                overlap=ScheduleOverlapPolicy.SKIP, catchup_window=timedelta(seconds=catchup)
            ),
        )

    return {
        ("identity.housekeeping", "ensure_sweep_schedule"): (
            Schedule(
                action=ScheduleActionStartWorkflow(
                    "SweepIdentityHousekeeping",
                    id="sweep-identity-housekeeping",
                    task_queue="sbam-ingest",
                ),
                spec=ScheduleSpec(
                    calendars=[
                        ScheduleCalendarSpec(hour=[ScheduleRange(3)], minute=[ScheduleRange(30)])
                    ]
                ),
                policy=skip,
            ),
            "created schedule sweep-identity-housekeeping",
        ),
        ("identity.idp_sync_relay", "ensure_relay_schedule"): (
            every("RelayIdpSync", "relay-idp-sync", 60, 300),
            "created schedule relay-idp-sync (every 0:01:00)",
        ),
        ("identity.keycloak_events", "ensure_import_schedule"): (
            every("ImportKeycloakEvents", "import-keycloak-events", 300, 600),
            "created schedule import-keycloak-events (every 0:05:00)",
        ),
    }


IDENTITY = _identity_expected()


@pytest.mark.parametrize("site", sorted(IDENTITY), ids=lambda s: s[0])
def test_identity_sites_create_the_exact_pre_refactor_schedule_and_log(
    site: tuple[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    module, name = site
    ensure = getattr(importlib.import_module(f"sbam_workers.{module}"), name)
    expected, created_log = IDENTITY[site]
    fresh = FakeClient(exists=False)
    with caplog.at_level(logging.INFO):
        asyncio.run(ensure(fresh))
    assert fresh.created is not None
    assert fresh.created[1] == expected  # every field, not just the described ones
    assert [r.getMessage() for r in caplog.records if "created schedule" in r.getMessage()] == [
        created_log
    ]


@pytest.mark.parametrize("site", sorted(IDENTITY), ids=lambda s: s[0])
def test_identity_sites_converge_a_paused_stale_schedule_to_the_exact_definition(
    site: tuple[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    module, name = site
    ensure = getattr(importlib.import_module(f"sbam_workers.{module}"), name)
    expected, _ = IDENTITY[site]
    existing = FakeClient(exists=True)
    with caplog.at_level(logging.INFO):
        asyncio.run(ensure(existing))
    assert existing.created is None and existing.updated is not None
    assert existing.updated.action == expected.action
    assert existing.updated.spec == expected.spec
    assert existing.updated.policy == expected.policy
    # the operator's pause is the one thing that is not overwritten (as before the refactor)
    assert existing.updated.state == ScheduleState(paused=True, note="operator")
    assert not [r for r in caplog.records if "created schedule" in r.getMessage()]
