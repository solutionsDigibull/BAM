"""Run-tree lineage calls (RED candidate; docs/security/job-lineage-candidate.md). Fixed SQL,
reviewed routines only.

* `create_root_lineage` (COMMAND, in the start command's transaction, after
  `create_user_attributed_grant`): records the
  ROOT run of a grant with its operation scope.
* `register_child_intent` (JOB, in the PARENT's activity, BEFORE the child workflow starts):
  persists the authorized
  intent for a deterministic child workflow id AND the run id the parent minted for it (SBAM's
  `run_id`, deterministic in the workflow).
  Nothing may act on it until bound.
* `bind_child_run` (JOB, the child's own first activity, with the identity Temporal gave it): binds
  the intent's run id
  under the parent's CURRENT authority; any other run id binds nothing. Until then every business
  mutation of the child is refused.
No Temporal call is made while these hold database locks; the caller commits first and starts the
child after.
"""

from sqlalchemy import text  # noqa: TID251 - reviewed routine calls, fixed SQL
from sqlalchemy.orm import Session

from sbam_api.core.job_command import JobRunRef, recovery_args


def create_root_lineage(session: Session, workflow_id: str, run_id: str, scope: str) -> None:
    session.execute(
        text("SELECT bam_auth.create_job_root_lineage_v1(:w, :r, :s)"),
        {"w": workflow_id, "r": run_id, "s": scope},
    )


def register_child_intent(
    session: Session, parent: JobRunRef, child: JobRunRef, child_scope: str
) -> str:
    """'registered' or 'replay'; raises the database refusal (SBAUT) when the parent lacks authority
    or policy."""
    generation, deployment, until = recovery_args(parent.tenant_id, f"spawn:{child.workflow_id}")
    result: str = session.execute(
        text("SELECT bam_auth.register_job_child_intent_v1(:pw, :pr, :cw, :cr, :cs, :g, :d, :u)"),
        {
            "g": generation,
            "d": deployment,
            "u": until,
            "pw": parent.workflow_id,
            "pr": parent.run_id,
            "cw": child.workflow_id,
            "cr": child.run_id,
            "cs": child_scope,
        },
    ).scalar_one()
    return result


def bind_child_run(session: Session, child: JobRunRef) -> str:
    """'bound' or 'replay'; refused when no authorized intent exists or the parent's authority is
    gone."""
    generation, deployment, until = recovery_args(child.tenant_id, f"bind:{child.workflow_id}")
    result: str = session.execute(
        text("SELECT bam_auth.bind_job_child_run_v1(:w, :r, :g, :d, :u)"),
        {"w": child.workflow_id, "r": child.run_id, "g": generation, "d": deployment, "u": until},
    ).scalar_one()
    return result
