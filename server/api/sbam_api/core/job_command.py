# ruff: noqa: E501
"""The JOB twin of `run_joined`: ONE durable-job activity under the RUN's authority (docs/security/job-authority.md).

Order inside one transaction on the tenant JOB principal (never a human session, never COMMAND credentials):
  1. C0 credential receipt bound to 'job' (`bam_auth.assert_job_credential_v1`), then the execution boundary;
  2. `bam_auth.job_run_capture_v1(workflow, run)`: takes tenant, project and the run grant FOR SHARE and HOLDS
     them to COMMIT; refuses (SBAUT, never retried) unless the tenant and project are eligible, the grant is live,
     unexpired and not revoked, and for USER_ATTRIBUTED / SESSION_BOUND runs the ORIGIN authority still stands;
  3. the journal slot `bam_auth.apply_job_operation_v1`, unique per (grant, activity): a committed activity
     retried is a REPLAY and its business step does NOT run again; the same activity with a different command or
     payload is a conflict;
  4. the business step in a savepoint, then the activity's audit row and ONE commit.
A revocation either waits for this commit or wins, and then the activity is refused with nothing committed.
Anything the business step raises rolls the whole transaction back, journal slot included, so a retry runs it.

Not covered here (stated, not hidden): the recovery-fence permit of the human path is not taken; the JOB
principal is bound by the same fixed-LOGIN barrier and the run grant, and a recovery fence for jobs is a Group-8
item."""

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text  # noqa: TID251 - three reviewed routine calls, fixed SQL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.identity.session_transactions import CustomerContext
from sbam_api.tenancy.credential_receipt import acquire_credential_receipt
from sbam_api.tenancy.principal_sessions import PrincipalPurpose, PrincipalUnavailableError

SBAUT = "SBAUT"

# The externally leased recovery fence (acquired OUTSIDE SQL, never from a request): the API sets it from its joined runtime,
# each worker process from `RECOVERY_LEASE_PATH`. Missing or stale => every job call is refused (RF1, fail closed).
_FENCE: Callable[[CustomerContext, Callable[[], datetime]], Any] | None = None


def set_recovery_fence(
    fence: Callable[[CustomerContext, Callable[[], datetime]], Any] | None,
) -> None:
    global _FENCE
    _FENCE = fence


def recovery_args(tenant_id: UUID | None, label: str) -> tuple[int, str, datetime]:
    """(generation, deployment, permit_until) for ONE routine call: a fresh permit, capped at 30 s by the fence itself."""
    fence = _FENCE
    if fence is None:
        raise JobRefusedError
    try:
        permit = fence(
            CustomerContext(label[:100], str(tenant_id or "unbound")), lambda: datetime.now(UTC)
        )
        return int(permit.generation), str(permit.deployment_id), permit.valid_until
    except Exception:
        raise JobRefusedError from None


class JobRefusedError(Exception):
    """The run's authority is gone, the journal conflicts, or the credential is not the tenant's JOB login.
    Carries no detail; never retried (a retry after a revocation never reopens authority)."""

    def __init__(self) -> None:
        super().__init__("job authority refused")


@dataclass(frozen=True)
class JobRunRef:
    tenant_id: UUID
    workflow_id: str
    run_id: str


@dataclass(frozen=True)
class JobOutcome[T]:
    replayed: bool  # the activity had already committed: the business step did NOT run again
    value: T | None


def _sqlstate(exc: DBAPIError) -> str | None:
    return getattr(getattr(exc, "orig", None), "sqlstate", None)


def assert_job_run_live(sessions: Any, ref: JobRunRef) -> None:
    """Refuse (`JobRefusedError`) unless the run's authority is live NOW: the read-only twin of
    `run_job_activity`'s steps 1-2 (C0 receipt, recovery permit, `bam_auth.job_run_capture_v1`), for a caller
    about to make an EXTERNAL effect that no rollback can undo (a Cognee write). It writes nothing: no journal
    slot, no audit row, and the transaction is rolled back, which also releases the SHARE locks the capture took.
    It is a point-in-time check, not a lock held across the external call: a revocation after it still lets that
    ONE call through, so gate every external call rather than a whole loop. No new routine or grant: the JOB
    login already holds `job_run_capture_v1`."""
    session: Session = sessions.for_tenant(ref.tenant_id, PrincipalPurpose.JOB)
    try:
        fixed = session.info.get("fixed_principal_binding")
        if fixed is None:
            raise JobRefusedError
        session.connection()
        acquire_credential_receipt(session, fixed)
        generation, deployment, until = recovery_args(
            ref.tenant_id, f"job:{ref.workflow_id}/{ref.run_id}"
        )
        session.execute(
            text("SELECT * FROM bam_auth.job_run_capture_v1(:w, :r, :g, :d, :u)"),
            {"w": ref.workflow_id, "r": ref.run_id, "g": generation, "d": deployment, "u": until},
        ).one()
        session.rollback()
    except DBAPIError as exc:
        session.rollback()
        if _sqlstate(exc) == SBAUT:
            raise JobRefusedError from None
        raise
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


def run_job_activity[T](
    sessions: Any,
    ref: JobRunRef,
    activity: str,
    fn: Callable[[Session], T],
    *,
    payload: Any,
    boundary: Callable[[Session, CustomerContext], None] | None = None,
) -> JobOutcome[T]:
    """`sessions.for_tenant(tenant_id, PrincipalPurpose.JOB)` supplies the pooled JOB root (as `RoutedSessions`)."""
    if not activity or len(activity) > 200:
        raise ValueError("a bounded activity id is required")
    fingerprint = hashlib.sha256(
        json.dumps([activity, payload], sort_keys=True, default=str).encode()
    ).hexdigest()
    session: Session = sessions.for_tenant(ref.tenant_id, PrincipalPurpose.JOB)
    try:
        fixed = session.info.get("fixed_principal_binding")
        if fixed is None:
            raise JobRefusedError
        session.connection()  # begin the ONE root before C0
        acquire_credential_receipt(session, fixed)
        if boundary is not None:
            boundary(
                session,
                CustomerContext(f"job:{ref.workflow_id}/{ref.run_id}"[:100], str(ref.tenant_id)),
            )
        generation, deployment, until = recovery_args(
            ref.tenant_id, f"job:{ref.workflow_id}/{ref.run_id}"
        )
        session.execute(
            text("SELECT * FROM bam_auth.job_run_capture_v1(:w, :r, :g, :d, :u)"),
            {"w": ref.workflow_id, "r": ref.run_id, "g": generation, "d": deployment, "u": until},
        ).one()
        slot = session.execute(
            text("SELECT bam_auth.apply_job_operation_v1(:w, :r, :a, :f, 'allow', 'activity')"),
            {"w": ref.workflow_id, "r": ref.run_id, "a": activity, "f": fingerprint},
        ).scalar_one()
        if slot == "replay":
            session.rollback()
            return JobOutcome(True, None)
        if slot != "recorded":
            raise JobRefusedError
        with session.begin_nested():
            value = fn(session)
        record(
            session,
            tenant_id=ref.tenant_id,
            actor_id=f"job:{ref.workflow_id}/{ref.run_id}"[:100],
            action="JOB_ACTIVITY_COMMITTED",
            entity_type="job_run",
            entity_id=ref.run_id[:64],
            correlation_id=f"job:{ref.run_id}"[:100],
            after={"activity": activity},
        )
        session.commit()
        return JobOutcome(False, value)
    except DBAPIError as exc:
        session.rollback()
        if _sqlstate(exc) == SBAUT:
            raise JobRefusedError from None
        raise
    except (PrincipalUnavailableError, JobRefusedError):
        session.rollback()
        raise
    except BaseException:
        session.rollback()  # the business step failed: the journal slot goes with it, a retry runs again
        raise
    finally:
        session.close()
