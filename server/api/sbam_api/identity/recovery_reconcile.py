"""Revoke `job_run_grants` orphaned by a recovery-generation bump or deployment rotation (backlog
item 2, migration 0117).

0115 stamped `job_run_grants.recovery_generation`/`deployment_id` at mint and taught
`job_run_capture_v1` to refuse a stale stamp (RF1-RF2, fail-closed): a restore or redeploy
mid-flight correctly blocks the orphaned grant's own activities, but nothing marks it revoked --
it just sits until its own lease naturally expires. This is the periodic job that revokes exactly
what capture would already refuse, tenant by tenant, through
`bam_auth.revoke_stale_recovery_grants_v1` (the identical RF1-RF2 predicate, so it can never revoke
a grant capture would still accept).

`bam_auth.caller_tenant_v1()` needs a real tenant JOB login, so this has nothing to do without
routing (`tenant_id=None`, the legacy single-pass session): the recovery fence is itself a
routed/production-path concept (`core/job_command.py`)."""

import logging
import uuid

from pydantic import BaseModel
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.core.job_grants import revoke_stale_recovery_grants
from sbam_api.ingest.repository import SYSTEM_RUN_KEY, system_run_id, system_run_recorded
from sbam_api.state_machine.service import SYSTEM_ACTOR_ID

log = logging.getLogger("sbam_api.identity.recovery_reconcile")


class ReconcileResult(BaseModel):
    revoked: int = 0


def reconcile_recovery_grants(
    session: Session, correlation_id: str, tenant_id: uuid.UUID | None
) -> ReconcileResult:
    """One tenant's sweep. DF-15 idempotency: a retry after the commit writes no second evidence
    row (though `revoke_stale_recovery_grants_v1` is itself naturally idempotent -- a repeat call
    simply finds nothing left to revoke)."""
    if tenant_id is None:
        return ReconcileResult()
    result = ReconcileResult(revoked=revoke_stale_recovery_grants(session, tenant_id))
    run_id = system_run_id(correlation_id)
    if result.revoked and not system_run_recorded(session, "recovery_reconcile", run_id):
        record(
            session,
            tenant_id=tenant_id,
            actor_id=SYSTEM_ACTOR_ID,
            action="RECOVERY_GRANTS_RECONCILED",
            entity_type="recovery_reconcile",
            entity_id=run_id,
            idempotency_key=SYSTEM_RUN_KEY,
            after=result.model_dump(),
            correlation_id=correlation_id,
        )
        session.commit()
    log.info("recovery grants reconciled: %s", result.model_dump())
    return result
