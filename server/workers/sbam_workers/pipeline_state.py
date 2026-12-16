"""Pipeline state activities (E10.1): state transitions and notifications, on every queue.

`apply_pipeline_transition` runs one transition through the state-machine service (#41): the row
lock, can_transition, the audit row and the outbox notification all happen in one DB transaction.
Its idempotency key ("<run>:<step>") makes an activity retry a no-op. If no table is registered
for the machine yet, it does nothing and says so. A create for a row that already exists is a no-op
too: the stage activity made it (the Workflow, by `create_workflow`, #91).

`notify` writes a notification that isn't a transition (reminder, failure with next action),
also through the append-only audit log + outbox, and also idempotent per key.
"""

import logging
from typing import Any

import sbam_api.projects.models  # registers Project for entity_model (#54)
import sbam_api.workflows.models  # noqa: F401 - registers Workflow for entity_model (#91)
from sbam_api.audit.outbox import dispatch_pending
from sbam_api.audit.repository import enqueue, find_by_key, record
from sbam_api.core.conventions import ApiError
from sbam_api.core.job_command import JobRefusedError, JobRunRef, run_job_activity
from sbam_api.core.job_lineage import bind_child_run, register_child_intent
from sbam_api.core.joined_command import JoinedBusinessSession
from sbam_api.db.repository import TenantContext
from sbam_api.db.routing import RoutedSessions
from sbam_api.notifications.sink import InAppSink
from sbam_api.state_machine import TransitionCommand, apply_create, apply_transition
from sbam_api.state_machine.registry import entity_model
from sbam_api.state_machine.service import SYSTEM_ACTOR_ID
from sbam_api.tenancy.credential_receipt import acquire_credential_receipt
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_contracts.pipeline import (
    BindChildRequest,
    NotifyRequest,
    RegisterChildRequest,
    TransitionOutcome,
    TransitionRequest,
)
from sbam_contracts.runs import TaskQueue
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from temporalio import activity
from temporalio.exceptions import ApplicationError

from sbam_workers.fenced import fenced_rerun
from sbam_workers.mirror import sessions
from sbam_workers.registry import activity_for

log = logging.getLogger("sbam_workers.pipeline_state")

__all__ = ["activity", "apply_pipeline_transition", "entity_model", "notify"]


def _apply(session: Session, req: TransitionRequest, model: Any) -> TransitionOutcome:
    """The transition itself (state-machine service: row lock, can_transition, audit, outbox). ENDS
    with `commit()`: on the fenced path the session is the job command's `JoinedBusinessSession`,
    where that is a flush.
    """
    ctx = TenantContext(req.tenant_id, req.project_id)
    existing = session.get(model, req.entity_id) if req.create else None
    if existing is not None and existing.tenant_id == req.tenant_id:
        return TransitionOutcome(applied=False, to_state=existing.state)
    if req.create:
        result = apply_create(
            session,
            ctx,
            model(id=req.entity_id),
            event=req.event,
            actor=req.actor,
            actor_id=req.actor_id,
            correlation_id=req.correlation_id,
            idempotency_key=req.idempotency_key,
        )
    else:
        result = apply_transition(
            session,
            ctx,
            TransitionCommand(
                model=model,
                entity_id=req.entity_id,
                event=req.event,
                actor=req.actor,
                actor_id=req.actor_id,
                correlation_id=req.correlation_id,
                idempotency_key=req.idempotency_key,
            ),
        )
    session.commit()
    return TransitionOutcome(applied=not result.replayed, to_state=result.to_state)


def _workflow_id() -> str:
    """The calling workflow's id as Temporal reports it (never from the input)."""
    workflow_id = activity.info().workflow_id
    if not workflow_id:
        raise ApplicationError(
            "workflow identity missing", type="TransitionRefused", non_retryable=True
        )
    return workflow_id


def _rejected(req: TransitionRequest, exc: ApiError) -> ApplicationError:
    return ApplicationError(
        f"{req.machine.value}.{req.event} rejected: {exc.code}",
        type="TransitionRejected",
        non_retryable=True,
    )


@activity_for(*TaskQueue)
@activity.defn(name="apply_pipeline_transition")
def apply_pipeline_transition(req: TransitionRequest) -> TransitionOutcome:
    model = entity_model(req.machine)
    if model is None:  # the machine's table doesn't exist yet
        return TransitionOutcome(applied=False)
    pool = sessions()
    if isinstance(
        pool, RoutedSessions
    ):  # Bar 2: under routing the run's CURRENT authority gates the write
        outcome = _fenced(pool, req, model)
    else:
        with pool() as session:
            try:
                outcome = _apply(session, req, model)
            except ApiError as exc:  # invalid transition / missing entity: retrying won't help
                session.rollback()
                raise _rejected(req, exc) from None
    _dispatch()
    return outcome


def _fenced(pool: RoutedSessions, req: TransitionRequest, model: Any) -> TransitionOutcome:
    """ONE job activity under the run grant (`run_job_activity`): the identity is the activity's own
    Temporal workflow id plus the run id its workflow minted; the database resolves it to the grant
    tree and re-judges the origin authority, tenant, project, lease and revocation NOW. A revoked /
    expired / unregistered run writes nothing.
    """
    if req.run_id is None:
        raise ApplicationError("run identity missing", type="TransitionRefused", non_retryable=True)
    ref = JobRunRef(req.tenant_id, _workflow_id(), str(req.run_id))

    def business(session: Session) -> TransitionOutcome:
        return _apply(JoinedBusinessSession(session), req, model)  # type: ignore[arg-type]

    activity_id = f"transition:{req.idempotency_key}"[:200]
    payload = [req.machine.value, str(req.entity_id), req.event, req.create]
    try:
        done = run_job_activity(pool, ref, activity_id, business, payload=payload)
    except JobRefusedError:
        raise ApplicationError(
            "the run is no longer authorized", type="TransitionRefused", non_retryable=True
        ) from None
    except ApiError as exc:
        raise _rejected(req, exc) from None
    if (
        done.replayed or done.value is None
    ):  # a committed activity retried: the retained outcome is "applied"
        return TransitionOutcome(applied=False)
    return done.value


@activity_for(*TaskQueue)
@activity.defn(name="register_job_child")
def register_job_child(req: RegisterChildRequest) -> None:
    """In the PARENT's activity, BEFORE it starts the child: persist the authorized intent (one job
    activity under the parent's grant: C0, live capture, journal slot, commit). No Temporal call
    happens while the locks are held; the workflow starts the child after this commit. Refused
    (parent revoked / no spawn authority) => non-retryable.
    """
    pool = sessions()
    if not isinstance(pool, RoutedSessions):
        return  # development without routing has no grants (legacy path)
    parent = JobRunRef(req.tenant_id, _workflow_id(), str(req.parent_run_id))
    child = JobRunRef(req.tenant_id, req.child_workflow_id, str(req.child_run_id))

    def business(session: Session) -> str:
        return register_child_intent(session, parent, child, req.scope)

    try:
        run_job_activity(
            pool, parent, f"spawn:{req.child_workflow_id}"[:200], business,
            payload=[req.child_workflow_id, str(req.child_run_id), req.scope],
        )  # fmt: skip
    except (JobRefusedError, DBAPIError):
        raise ApplicationError(
            "child start is not authorized", type="SpawnRefused", non_retryable=True
        ) from None


@activity_for(*TaskQueue)
@activity.defn(name="bind_job_child")
def bind_job_child(req: BindChildRequest) -> None:
    """The child's first activity: bind its run id to the parent-registered intent (only the run id
    the parent authorized binds; the parent's CURRENT authority is re-checked inside). Until this
    commits every business mutation of the child is refused.
    """
    pool = sessions()
    if not isinstance(pool, RoutedSessions):
        return
    child = JobRunRef(req.tenant_id, _workflow_id(), str(req.run_id))
    session = pool.for_tenant(req.tenant_id, PrincipalPurpose.JOB)
    try:
        fixed = session.info.get("fixed_principal_binding")
        if fixed is None:
            raise JobRefusedError
        session.connection()
        acquire_credential_receipt(session, fixed)
        bind_child_run(session, child)
        session.commit()
    except (JobRefusedError, DBAPIError):
        session.rollback()
        raise ApplicationError(
            "child run is not authorized", type="SpawnRefused", non_retryable=True
        ) from None
    finally:
        session.close()


@activity_for(*TaskQueue)
@activity.defn(name="notify")
def notify(req: NotifyRequest) -> None:
    ctx_entity = str(req.entity_id)

    def business(session: Session) -> None:
        if find_by_key(session, req.tenant_id, req.entity_type, ctx_entity, req.idempotency_key):
            return  # already notified (activity retry)
        audit = record(
            session,
            tenant_id=req.tenant_id,
            actor_id=SYSTEM_ACTOR_ID,
            action=req.type,
            entity_type=req.entity_type,
            entity_id=ctx_entity,
            after=dict(req.payload),
            correlation_id=req.correlation_id,
            idempotency_key=req.idempotency_key,
        )
        enqueue(
            session,
            tenant_id=req.tenant_id,
            audit_id=audit.id,
            type=req.type,
            payload={"project_id": str(req.project_id), "entity_id": ctx_entity, **req.payload},
        )
        session.commit()  # fenced path: a flush (JoinedBusinessSession), same as `_apply`

    pool = sessions()
    if isinstance(pool, RoutedSessions):  # Bar 2: the run's CURRENT authority gates the write
        if req.run_id is None:
            raise ApplicationError(
                "run identity missing", type="TransitionRefused", non_retryable=True
            )
        fenced_rerun(
            pool,
            req.tenant_id,
            req.run_id,
            f"notify:{req.idempotency_key}"[:200],
            [req.type, ctx_entity],
            business,
        )
    else:
        with pool() as session:
            business(session)
    _dispatch()


def _dispatch() -> None:
    """After commit only; a failed dispatch leaves the row pending for the next pass. The sink is
    the in-app `notifications` table (E10.4)."""
    try:
        dispatch_pending(sessions(), InAppSink(sessions()))
    except Exception as exc:
        log.warning("notification dispatch failed", extra={"exc_type": type(exc).__name__})
