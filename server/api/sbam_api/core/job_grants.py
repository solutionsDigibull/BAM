# ruff: noqa: E501
"""Create a durable job run's grant inside the caller's joined COMMAND transaction (docs/security/job-authority.md).

One fixed call of the reviewed `bam_auth.create_job_run_grant_v1` (COMMAND group EXECUTE; idempotent: the same
start twice is the same grant). The grant is the activities' authority: USER_ATTRIBUTED, so ordinary logout does not
kill legitimate durable work, while the origin user's loss of authority (disabled, unassigned) does.
"""

import uuid

from sqlalchemy import text  # noqa: TID251 - one reviewed routine call, fixed SQL
from sqlalchemy.orm import Session


def create_user_attributed_grant(
    session: Session,
    project_id: uuid.UUID | None,
    workflow_id: str,
    run_id: str,
    origin_user: uuid.UUID,
    max_seconds: int,
) -> uuid.UUID:
    """A tenant-scope run (`project_id=None`) needs the 0110 routine change; until it is cleared the routine refuses."""
    grant: uuid.UUID = session.execute(
        text(
            "SELECT bam_auth.create_job_run_grant_v1(:p, :w, :r, 'USER_ATTRIBUTED', :u, NULL, :s)"
        ),
        {"p": project_id, "w": workflow_id, "r": run_id, "u": origin_user, "s": max_seconds},
    ).scalar_one()
    return grant
