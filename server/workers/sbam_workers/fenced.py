"""Shared Bar-2 wrapper for worker activities that commit a run's business/derived state
(job-authority.md, a6-lineage).

`run_fenced(pool, tenant_id, run_id, activity_id, payload, business)` runs ONE journaled job
activity under the run's CURRENT authority: C0, live capture (descendants resolve to the root grant
through the lineage, judged against the recovery fence), journal slot, savepoint business step, one
commit. The identity is the activity's own Temporal workflow id plus the run id its workflow minted
(never a bearer). Not routed (dev) => `business` runs on a plain session unchanged. Business code
that used to `commit()` runs on `JoinedBusinessSession` (commit is a flush). A revoked / expired /
unregistered / fence-stale run raises non-retryable `RunRefused` with nothing written."""

import os
import uuid
from collections.abc import Callable
from typing import Any, cast

from sbam_api.core.job_command import (
    JobRefusedError,
    JobRunRef,
    assert_job_run_live,
    run_job_activity,
)
from sbam_api.core.joined_command import JoinedBusinessSession
from sbam_api.core.settings import deployed_env
from sbam_api.db.routing import RoutedSessions
from sqlalchemy.orm import Session
from temporalio import activity
from temporalio.exceptions import ApplicationError

REFUSED = "RunRefused"

__all__ = ["activity", "assert_run_live", "fenced_rerun", "run_fenced"]


def run_fenced[T](
    pool: Any,
    tenant_id: uuid.UUID,
    run_id: uuid.UUID | str | None,
    activity_id: str,
    payload: Any,
    business: Callable[[Session], T],
    on_replay: Callable[[Session], T] | None = None,
) -> T | None:
    """`on_replay(session)` rebuilds the return value of an activity whose effect already committed
    (a
    Temporal retry): it runs on a plain READ session, never writes, and is rolled back."""
    if not isinstance(pool, RoutedSessions):
        # Only dev/test may run the unfenced business path; a deployed process without routing
        # refuses (defence in depth behind the WorkerSettings boot refusal).
        if deployed_env(os.environ.get("SBAM_ENV", "development")):
            raise ApplicationError("run fence unavailable", type=REFUSED, non_retryable=True)
        with pool() as session:
            return business(session)
    workflow_id = activity.info().workflow_id
    if run_id is None or not workflow_id:
        raise ApplicationError("run identity missing", type=REFUSED, non_retryable=True)
    ref = JobRunRef(tenant_id, workflow_id, str(run_id))
    try:
        done = run_job_activity(
            pool,
            ref,
            activity_id[:200],
            lambda s: business(JoinedBusinessSession(s)),  # type: ignore[arg-type]
            payload=payload,
        )
    except JobRefusedError:
        raise ApplicationError(
            "the run is no longer authorized", type=REFUSED, non_retryable=True
        ) from None
    if done.replayed and on_replay is not None:
        with pool() as read:
            try:
                return on_replay(read)
            finally:
                read.rollback()
    return done.value  # None on a replay without `on_replay`: the committed effect already stands


def fenced_rerun[T](
    pool: Any,
    tenant_id: uuid.UUID,
    run_id: uuid.UUID | str | None,
    activity_id: str,
    payload: Any,
    business: Callable[[Session], T],
) -> T:
    """`run_fenced` for a business step that is idempotent by its own natural key (it finds what it
    already wrote): a retry of an activity that already committed re-runs the step on a plain
    session as a READ — `commit()` is a flush, the session is rolled back, nothing persists — and
    returns what the committed rows say."""

    def rerun(read: Session) -> T:
        return business(JoinedBusinessSession(read))  # type: ignore[arg-type]

    return cast(T, run_fenced(pool, tenant_id, run_id, activity_id, payload, business, rerun))


def assert_run_live(pool: Any, tenant_id: uuid.UUID, run_id: uuid.UUID | str | None) -> None:
    """Refuse (non-retryable `RunRefused`) unless the run's authority is live now.

    Call it IMMEDIATELY BEFORE an external effect no rollback can undo (a Cognee write). Same rules
    as `run_fenced`: unrouted dev/test passes (no run authority exists to check), an unrouted
    deployed process refuses, a missing identity refuses. Writes nothing."""
    if not isinstance(pool, RoutedSessions):
        if deployed_env(os.environ.get("SBAM_ENV", "development")):
            raise ApplicationError("run fence unavailable", type=REFUSED, non_retryable=True)
        return
    workflow_id = activity.info().workflow_id
    if run_id is None or not workflow_id:
        raise ApplicationError("run identity missing", type=REFUSED, non_retryable=True)
    try:
        assert_job_run_live(pool, JobRunRef(tenant_id, workflow_id, str(run_id)))
    except JobRefusedError:
        raise ApplicationError(
            "the run is no longer authorized", type=REFUSED, non_retryable=True
        ) from None
