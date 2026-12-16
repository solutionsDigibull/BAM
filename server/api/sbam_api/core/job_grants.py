# ruff: noqa: E501
"""Create a durable job run's grant inside the caller's joined COMMAND transaction (docs/security/job-authority.md).

One fixed call of the reviewed `bam_auth.create_job_run_grant_v1` (COMMAND group EXECUTE; idempotent: the same
start twice is the same grant). The grant is the activities' authority: USER_ATTRIBUTED, so ordinary logout does not
kill legitimate durable work, while the origin user's loss of authority (disabled, unassigned) does.
"""

import uuid

from sqlalchemy import text  # noqa: TID251 - one reviewed routine call, fixed SQL
from sqlalchemy.orm import Session

from sbam_api.core.job_command import recovery_args


def create_user_attributed_grant(
    session: Session,
    project_id: uuid.UUID | None,
    workflow_id: str,
    run_id: str,
    origin_user: uuid.UUID,
    max_seconds: int,
) -> uuid.UUID:
    """`project_id=None` is a tenant-scope run (migration 0110): only for an ACTIVE tenant admin origin."""
    tenant = session.info.get("tenant_id")
    generation, deployment, until = recovery_args(tenant, f"grant:{workflow_id}")
    grant: uuid.UUID = session.execute(
        text(
            "SELECT bam_auth.create_job_run_grant_v1(:p, :w, :r, 'USER_ATTRIBUTED', :u, NULL, :s, :g, :d, :t)"
        ),
        {
            "p": project_id,
            "w": workflow_id,
            "r": run_id,
            "u": origin_user,
            "s": max_seconds,
            "g": generation,
            "d": deployment,
            "t": until,
        },
    ).scalar_one()
    return grant


def mint_system_grant(
    session: Session,
    tenant_id: uuid.UUID,
    scope: str,
    project_id: uuid.UUID | None,
    workflow_id: str,
    run_id: str,
    max_seconds: int,
) -> uuid.UUID:
    """A system-initiated run (`bam_auth.mint_system_job_grant_v1`, JOB login): TENANT_DURABLE, scope-catalog bounded,
    stamped with the current recovery permit. The caller has already read the committed fact that justifies the start.
    """
    generation, deployment, until = recovery_args(tenant_id, f"system:{scope}")
    minted: uuid.UUID = session.execute(
        text("SELECT bam_auth.mint_system_job_grant_v1(:s, :p, :w, :r, :m, :g, :d, :t)"),
        {
            "s": scope,
            "p": project_id,
            "w": workflow_id,
            "r": run_id,
            "m": max_seconds,
            "g": generation,
            "d": deployment,
            "t": until,
        },
    ).scalar_one()
    return minted


def revoke_stale_recovery_grants(session: Session, tenant_id: uuid.UUID) -> int:
    """Revoke this tenant's grants `bam_auth.job_run_capture_v1` would already refuse for a stale
    recovery stamp (RF1/RF2) -- orphaned by a recovery-generation bump or deployment rotation that
    happened mid-flight. Revokes nothing a live activity could still capture: the routine applies the
    identical predicate. The caller commits."""
    generation, deployment, _until = recovery_args(tenant_id, "system:recovery_reconcile")
    revoked: int = session.execute(
        text("SELECT bam_auth.revoke_stale_recovery_grants_v1(:g, :d)"),
        {"g": generation, "d": deployment},
    ).scalar_one()
    return revoked
