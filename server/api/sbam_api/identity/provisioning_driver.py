# ruff: noqa: E501
"""One tenant's pass of the operation-owned provisioning: discover accepted invitations, advance every due
operation by up to one full run, settle the exhausted ones (ADR 0050).

Pure orchestration over `discover` and `step`, so it is the same code for the worker and the tests. No state of its
own: everything is in the operation rows, so a crash anywhere leaves a state the next pass resumes (a claim that
expired is re-claimable, a PREPARED operation continues at activation, the marker proves ownership). Bounded: at
most `limit` operations per pass and four stages per operation; a stage that is not ready simply waits for the
next pass."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sbam_api.audit.repository import record
from sbam_api.db.repository import TenantContext
from sbam_api.identity.invitation_discovery import discover, discover_approvals
from sbam_api.identity.invitation_provisioning import step
from sbam_api.identity.provisioning_mirror_repository import RoutineMirror, SessionFactory
from sbam_api.identity.provisioning_provider import ProvisioningProvider
from sbam_api.identity.provisioning_repository import ProvisioningRepository

STAGES_PER_PASS = (
    4  # PENDING -> PREPARED -> ACTIVE -> COMPLETE needs three; one spare for a replayed stage
)
ADVANCED = ("PREPARED", "ACTIVE")


@dataclass(frozen=True)
class DriveResult:
    discovered: int = 0
    advanced: int = 0
    settled: int = 0

    def __add__(self, other: "DriveResult") -> "DriveResult":
        return DriveResult(
            self.discovered + other.discovered,
            self.advanced + other.advanced,
            self.settled + other.settled,
        )


def drive_tenant(
    factory: SessionFactory,
    ctx: TenantContext,
    provider: ProvisioningProvider,
    *,
    mirror: RoutineMirror | None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    limit: int = 20,
) -> DriveResult:
    discovered = discover(factory, ctx) + discover_approvals(factory, ctx)
    with factory() as session:
        due = ProvisioningRepository(session, ctx).due_ids(clock(), limit)
        session.rollback()  # no connection or lock is held while the provider answers
    advanced = 0
    for operation_id in due:
        for _ in range(STAGES_PER_PASS):
            outcome = step(factory, ctx, operation_id, provider, clock=clock, mirror=mirror)
            if outcome not in ADVANCED:
                break  # COMPLETE, RETRY, REFUSED, LOST_LEASE, NO_WORK: wait for the next pass
            advanced += 1
    settled = 0
    with factory() as session:
        for operation_id in ProvisioningRepository(session, ctx).fail_exhausted(clock()):
            record(
                session,
                tenant_id=ctx.tenant_id,
                actor_id="system",
                action="PROVISIONING_FAILED",
                entity_type="identity_provisioning",
                entity_id=str(operation_id),
                correlation_id=f"provisioning:{operation_id}",
                after={"state": "FAILED", "error": "RETRY_EXHAUSTED"},
            )
            settled += 1
        session.commit()
    return DriveResult(discovered, advanced, settled)
