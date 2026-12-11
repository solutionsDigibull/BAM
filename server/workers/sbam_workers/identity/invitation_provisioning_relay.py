# ruff: noqa: E501
"""`RelayInvitationProvisioning` (ADR 0050): drive operation-owned FDE provisioning for every tenant.

An accepted FDE invitation becomes one durable provisioning operation (`discover`), which is then advanced
prepare-disabled -> commit -> activate -> deliver setup (`step`). Runs as each tenant's own JOB principal
(`mirror.sessions()`), so it can only ever see and change that tenant: operation rows through its reviewed column
grants, membership rows ONLY through the authority routines (`RoutineMirror`). Every stage is committed before the
next and no database connection is held across a Keycloak call. Idempotent and crash-safe: the operation row is the
only state, and a re-run resumes whatever a crash left. Without Keycloak admin settings, or without routing ON, the
activity does nothing and says so in the log (this path needs the JOB authority; there is no legacy fallback).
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
    from sbam_api.db.repository import TenantContext
    from sbam_api.db.routing import RoutedSessions
    from sbam_api.identity.provisioning_driver import DriveResult, drive_tenant
    from sbam_api.identity.provisioning_mirror_repository import RoutineMirror
    from sbam_api.identity.provisioning_provider import KeycloakProvisioning
    from sbam_api.tenancy.principal_sessions import PrincipalPurpose
    from sbam_contracts.runs import TaskQueue

    from sbam_workers import mirror
    from sbam_workers.registry import activity_for, startup_for, workflow_for
    from sbam_workers.schedules import ensure_schedule
    from sbam_workers.settings import WorkerSettings

RELAY_WORKFLOW = "RelayInvitationProvisioning"
RELAY_SCHEDULE_ID = "relay-invitation-provisioning"
RELAY_EVERY = timedelta(minutes=1)
log = logging.getLogger("sbam_workers.identity.invitation_provisioning_relay")


class ProvisioningRelayResult(BaseModel):
    discovered: int = 0
    advanced: int = 0
    settled: int = 0
    failed_tenants: int = 0
    skipped: str | None = None


def provider_from(settings: WorkerSettings) -> KeycloakProvisioning | None:
    secret = settings.keycloak_admin_client_secret
    if secret is None or settings.keycloak_internal_url is None:
        return None
    realm_url = str(settings.keycloak_internal_url).rstrip("/")
    return KeycloakProvisioning(
        realm_url, settings.keycloak_admin_client_id, secret.get_secret_value()
    )


@activity_for(TaskQueue.INGEST)
@activity.defn(name="relay_invitation_provisioning")
def relay_invitation_provisioning(as_of: datetime) -> ProvisioningRelayResult:
    settings = WorkerSettings()  # type: ignore[call-arg]
    provider = provider_from(settings)
    if provider is None:
        log.info("invitation provisioning not relayed: KEYCLOAK_ADMIN_CLIENT_SECRET / URL not set")
        return ProvisioningRelayResult(skipped="not configured")
    sessions = mirror.sessions()
    if not isinstance(sessions, RoutedSessions):
        log.info(
            "invitation provisioning not relayed: requires DB_ROUTING=on (tenant JOB principals)"
        )
        return ProvisioningRelayResult(skipped="routing off")
    total, failed = DriveResult(), 0
    for tenant in sessions.job_tenants():  # one restricted JOB principal per bound tenant
        try:
            total += drive_tenant(
                partial(sessions.for_tenant, tenant, PrincipalPurpose.JOB),
                TenantContext(tenant),
                provider,
                mirror=RoutineMirror(),
            )
        except Exception as exc:  # one tenant never stops the others; no detail is logged
            failed += 1
            log.warning(
                "invitation provisioning tenant failed", extra={"exc_type": type(exc).__name__}
            )
    if total.discovered or total.advanced or total.settled or failed:
        log.info(
            "invitation provisioning relayed: discovered=%s advanced=%s settled=%s failed_tenants=%s",
            total.discovered, total.advanced, total.settled, failed,
        )  # fmt: skip
    return ProvisioningRelayResult(
        discovered=total.discovered,
        advanced=total.advanced,
        settled=total.settled,
        failed_tenants=failed,
    )


@workflow_for(TaskQueue.INGEST)
@workflow.defn(name=RELAY_WORKFLOW)
class RelayInvitationProvisioning:
    @workflow.run
    async def run(self) -> ProvisioningRelayResult:
        result: ProvisioningRelayResult = await workflow.execute_activity(
            relay_invitation_provisioning,
            workflow.now(),
            start_to_close_timeout=timedelta(minutes=4),
            retry_policy=RetryPolicy(maximum_attempts=2, initial_interval=timedelta(seconds=10)),
        )
        return result  # an operation the provider could not take is retried by the next tick


def relay_schedule() -> Schedule:
    return Schedule(
        action=ScheduleActionStartWorkflow(
            RELAY_WORKFLOW, id=RELAY_SCHEDULE_ID, task_queue=TaskQueue.INGEST.value
        ),
        spec=ScheduleSpec(intervals=[ScheduleIntervalSpec(every=RELAY_EVERY)]),
        policy=SchedulePolicy(
            overlap=ScheduleOverlapPolicy.SKIP,  # a slow run is never doubled
            catchup_window=timedelta(minutes=5),
        ),
    )


@startup_for(TaskQueue.INGEST)
async def ensure_provisioning_relay_schedule(client: Client) -> None:
    """Create the schedule, or bring an existing one back to this definition (idempotent)."""
    wanted = relay_schedule()
    if await ensure_schedule(client, RELAY_SCHEDULE_ID, wanted):
        log.info("created schedule %s (every %s)", RELAY_SCHEDULE_ID, RELAY_EVERY)
