"""Run mirror updates (E1.7): the `update_run_mirror` activity and the reconciler.

Workflows call `update_run_mirror` on every stage change and at the end. It is idempotent and keyed
by the Temporal execution. If the API hasn't written the row yet (a fast workflow can get here
first) it raises a retryable error, so Temporal retries it with backoff.

`reconcile` repairs rows left RUNNING when an update was lost (e.g. the DB was down when the
workflow finished): it asks Temporal for the real status of each stale RUNNING row.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sbam_api.db.platform_jobs import run_per_tenant_scoped
from sbam_api.db.repository import TenantContext
from sbam_api.db.routing import worker_tenant_scope
from sbam_api.db.session import WORKER_TIMEOUTS, engine_url, make_engine, make_sessionmaker
from sbam_api.temporal.repository import TemporalRunRepository, unfinished_runs
from sbam_contracts.runs import MirrorUpdate, RunState, TaskQueue
from sqlalchemy.orm import Session, sessionmaker
from temporalio import activity
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.exceptions import ApplicationError
from temporalio.service import RPCError, RPCStatusCode

from sbam_workers.registry import activity_for
from sbam_workers.settings import WorkerSettings

STATUS = {
    WorkflowExecutionStatus.COMPLETED: RunState.COMPLETED,
    WorkflowExecutionStatus.FAILED: RunState.FAILED,
    WorkflowExecutionStatus.CANCELED: RunState.CANCELLED,
    WorkflowExecutionStatus.TERMINATED: RunState.TERMINATED,
    WorkflowExecutionStatus.TIMED_OUT: RunState.TIMED_OUT,
}

_sessions: sessionmaker[Session] | None = None
_configured = False  # set only by configure() itself, never by sessions()' own lazy build below:
# _stale_rows' routing decision must not depend on whether something else already called
# sessions() this process (e.g. start_orphans, every loop iteration, whether or not it finds
# anything) and so incidentally populated _sessions.


def configure(sessions: sessionmaker[Session]) -> None:
    """Use these sessions (tests, bootstrap). Otherwise built from DATABASE_URL on first use."""
    global _sessions, _configured
    _sessions = sessions
    _configured = True


def sessions() -> sessionmaker[Session]:
    global _sessions
    if _sessions is None:
        settings = WorkerSettings()  # type: ignore[call-arg]
        if settings.db_routing == "on":
            from sbam_api.db.session import build_sessions

            _sessions = build_sessions(settings)  # per-tenant JOB principals; no legacy engine
        else:
            _sessions = make_sessionmaker(
                make_engine(
                    settings.database_url, timeouts=WORKER_TIMEOUTS, **pool_options(settings)
                )
            )
    return _sessions


def pool_options(settings: WorkerSettings) -> dict[str, Any]:
    """Pool arguments for the mirror engine. SQLite (tests) has no sized pool, so only a
    PostgreSQL URL gets them."""
    if not engine_url(settings.database_url).startswith("postgresql"):
        return {}
    return {
        "pool_size": settings.database_pool_size,
        "max_overflow": settings.database_max_overflow,
        "pool_timeout": settings.database_pool_timeout,
        "pool_recycle": settings.database_pool_recycle_seconds,
    }


def dispose() -> None:
    """Close the mirror's pooled sockets (worker shutdown). The next use builds them again."""
    global _sessions
    sessions_, _sessions = _sessions, None
    if sessions_ is None:
        return
    manager = getattr(sessions_, "manager", None)  # routed: per-principal pools
    if manager is not None:
        manager.close()
        return
    bind = sessions_.kw.get("bind")
    if bind is not None:
        bind.dispose()


def _apply(update: MirrorUpdate) -> bool:
    with sessions()() as session:
        repo = TemporalRunRepository(session, TenantContext(update.tenant_id, update.project_id))
        done = repo.apply(
            update.temporal_workflow_id,
            update.temporal_run_id,
            update.state,
            update.current_stage,
            update.last_error,
        )
        session.commit()
        return done


@activity_for(*TaskQueue)
@activity.defn(name="update_run_mirror")
def update_run_mirror(update: MirrorUpdate) -> None:
    if not _apply(update):
        raise ApplicationError("mirror row not written yet", type="MirrorRowMissing")


async def reconcile(client: Client, older_than: timedelta = timedelta(minutes=1)) -> int:
    """Fix RUNNING rows whose execution already ended. Returns how many rows changed."""
    cutoff = datetime.now(UTC) - older_than
    rows = await asyncio.to_thread(_stale_rows, cutoff)
    fixed = 0
    for tenant_id, project_id, workflow_id, run_id, stage in rows:
        error: str | None = None
        try:
            status = (
                await client.get_workflow_handle(workflow_id, run_id=run_id).describe()
            ).status
            state = STATUS.get(status) if status is not None else None
        except RPCError as exc:
            if exc.status != RPCStatusCode.NOT_FOUND:
                continue  # Temporal unreachable: try again next round
            state, error = RunState.FAILED, "execution not found in Temporal"
        if state is None:  # still running
            continue
        if state is not RunState.COMPLETED and error is None:
            error = f"run ended {state.value.lower()} (repaired by reconciler)"
        update = MirrorUpdate(
            tenant_id=tenant_id,
            project_id=project_id,
            temporal_workflow_id=workflow_id,
            temporal_run_id=run_id,
            state=state,
            current_stage=stage,
            last_error=error,
        )
        with worker_tenant_scope(tenant_id):
            if await asyncio.to_thread(_apply, update):
                fixed += 1
    return fixed


def _stale_rows(cutoff: datetime) -> list[tuple[UUID, UUID, str, str, str | None]]:
    if not _configured:
        settings = WorkerSettings()  # type: ignore[call-arg]
        if settings.db_routing == "on":
            # Routing ON: a JOB principal has no cross-tenant session to list RUNNING rows of
            # every tenant with, so this genuinely cross-tenant read goes through the reviewed
            # platform routine, same as identity housekeeping's retention sweeps.
            from sbam_api.db.platform_access import PlatformJobs

            if settings.platform_jobs_config is None:
                raise ApplicationError("platform jobs not configured", type="PlatformUnavailable")
            platform = PlatformJobs.from_config(settings.platform_jobs_config)
            try:
                return platform.stale_temporal_runs(cutoff)
            finally:
                platform.close()
    with sessions()() as session:
        return [
            (r.tenant_id, r.project_id, r.temporal_workflow_id, r.temporal_run_id, r.current_stage)
            for r in unfinished_runs(session, cutoff)
        ]


MAX_START_ATTEMPTS = (
    5  # re-drives of ONE committed start before it is compensated to a terminal failed state
)


async def start_orphans(client: Client, older_than: timedelta = timedelta(minutes=2)) -> int:
    """Re-drive pipeline starts that COMMITTED but never reached Temporal (the process died between
    the commit and the start). NOT_FOUND on the deterministic id => start it with the committed run
    id (the `conflict=FAIL` policy makes a race with the inline start or another sweeper harmless);
    a CLOSED or still RUNNING execution is left to `reconcile` and never restarted. A start
    Temporal keeps rejecting is compensated to the retryable failed state once `MAX_START_ATTEMPTS`
    is reached. Returns starts driven. Swept tenant by tenant under routing
    (`run_per_tenant_scoped`): the candidate query and every compensation below run inside that
    tenant's `worker_tenant_scope`."""
    from sbam_api.pipeline import service as pipeline
    from sbam_api.temporal.service import PipelineRunning
    from sbam_contracts.runs import pipeline_workflow_id

    cutoff = datetime.now(UTC) - older_than

    async def _sweep() -> int:
        candidates = await asyncio.to_thread(_orphans, cutoff)
        driven = 0
        for orphan in candidates:
            workflow_id = pipeline_workflow_id(orphan.project_id)
            try:
                described = await client.get_workflow_handle(workflow_id).describe()
            except RPCError as exc:
                if exc.status != RPCStatusCode.NOT_FOUND:
                    continue  # Temporal unreachable: next round
            else:
                # The execution exists (running or closed) but its run row was never written (the
                # process died between the Temporal start and the mirror write): link it,
                # idempotently. Never a second start; a closed execution is then repaired by
                # `reconcile` (the row starts RUNNING).
                temporal_run_id = getattr(described, "run_id", None)
                if temporal_run_id:
                    try:
                        pipeline_input = await asyncio.to_thread(_rebuild_input, orphan)
                        from sbam_api.temporal.service import _record

                        spec = pipeline.pipeline_spec(pipeline_input)
                        await asyncio.to_thread(_record, sessions(), spec, temporal_run_id)
                        driven += 1
                    except Exception:  # noqa: S110 - one record failed: next round retries
                        pass  # next round
                continue
            if orphan.attempts >= MAX_START_ATTEMPTS:
                await asyncio.to_thread(_abandon, orphan)
                continue
            await asyncio.to_thread(_note_attempt, orphan)
            try:
                pipeline_input = await asyncio.to_thread(_rebuild_input, orphan)
                await pipeline.start_pipeline(
                    client, sessions(), pipeline_input, with_search_attributes=True
                )
                driven += 1
            except PipelineRunning:
                continue  # lost the race to the inline start: harmless
            except Exception:  # noqa: S112 - transient (Temporal/DB down): retried next round
                continue
        return driven

    return await run_per_tenant_scoped(sessions(), "start-sweep", _sweep)


def _orphans(cutoff: datetime) -> list[Any]:
    from sbam_api.temporal.repository import orphan_starts

    with sessions()() as session:
        return orphan_starts(session, cutoff)


def _note_attempt(orphan: Any) -> None:
    from sbam_api.audit.repository import record

    with sessions()() as session:
        record(
            session,
            tenant_id=orphan.tenant_id,
            actor_id="SYSTEM",
            action="PIPELINE_START_SWEPT",
            entity_type="project",
            entity_id=str(orphan.project_id),
            correlation_id="start-sweep",
            after={"run_id": str(orphan.run_id), "attempt": orphan.attempts + 1},
        )
        session.commit()


def _rebuild_input(orphan: Any) -> Any:
    """The same input the committed start would have sent: documents from the database, resume per
    state."""
    from sbam_api.ingest.repository import DocumentVersionRepository
    from sbam_api.pipeline import service as pipeline
    from sbam_contracts.pipeline import PipelineInput
    from sbam_contracts.state_machines import ProjectPipelineState as P

    ctx = TenantContext(orphan.tenant_id, orphan.project_id)
    with sessions()() as session:
        documents = DocumentVersionRepository(session, ctx).active_ids()
        resume = (
            pipeline._resume(session, _User(orphan, ctx), orphan.project_id, P.KNOWLEDGE_FAILED)
            if orphan.before == P.KNOWLEDGE_FAILED.value
            else None
        )
    return PipelineInput(
        tenant_id=orphan.tenant_id,
        project_id=orphan.project_id,
        run_id=orphan.run_id,
        correlation_id="start-sweep",
        actor_id=orphan.actor_id,
        document_version_ids=documents,
        search_attributes=True,
        resume=resume,
    )


class _User:
    """The minimum `pipeline._resume` reads from a CurrentUser: its tenant/project context."""

    def __init__(self, orphan: Any, ctx: TenantContext) -> None:
        self._ctx = ctx

    def context(self, project_id: UUID | None = None) -> TenantContext:
        return self._ctx


def _abandon(orphan: Any) -> None:
    """Bounded: the start never reached Temporal in MAX_START_ATTEMPTS re-drives. The project
    returns
    to the retryable failed state (the FDE can start again) and the abandonment is audited once."""
    from sbam_api.audit.repository import record
    from sbam_api.pipeline.joined import failed_event
    from sbam_api.projects.models import Project
    from sbam_api.state_machine.service import TransitionCommand, apply_transition
    from sbam_contracts.state_machines import Actor
    from sbam_contracts.state_machines import ProjectPipelineState as P

    ctx = TenantContext(orphan.tenant_id, orphan.project_id)
    with sessions()() as session:
        apply_transition(
            session,
            ctx,
            TransitionCommand(
                model=Project,
                entity_id=orphan.project_id,
                event=failed_event(P(orphan.before)),
                actor=Actor.SYSTEM,
                actor_id="SYSTEM",
                correlation_id="start-sweep",
                idempotency_key=f"{orphan.run_id}:start_abandoned",
            ),
        )
        record(
            session,
            tenant_id=orphan.tenant_id,
            actor_id="SYSTEM",
            action="PIPELINE_START_ABANDONED",
            entity_type="project",
            entity_id=str(orphan.project_id),
            correlation_id="start-sweep",
            after={"run_id": str(orphan.run_id), "attempts": orphan.attempts},
            idempotency_key=f"{orphan.run_id}:start_abandoned",
        )
        session.commit()


async def start_orphan_rebuilds(
    client: Client, older_than: timedelta = timedelta(minutes=2)
) -> int:
    """`start_orphans` for `KnowledgeRebuild`: a committed BUILDING version whose execution was
    never
    started (NOT_FOUND on `knowledge-<project>`) is started with the committed run id; an existing
    execution without a run row is linked; bounded, then the version is compensated to FAILED.
    Swept tenant by tenant under routing (`run_per_tenant_scoped`)."""
    from sbam_api.knowledge.service import rebuild_spec
    from sbam_api.temporal.service import PipelineRunning, _record, start_run
    from sbam_contracts.knowledge import knowledge_workflow_id
    from temporalio.common import WorkflowIDConflictPolicy

    cutoff = datetime.now(UTC) - older_than

    async def _sweep() -> int:
        candidates = await asyncio.to_thread(_orphan_rebuilds, cutoff)
        driven = 0
        for orphan in candidates:
            spec = rebuild_spec(orphan.tenant_id, orphan.project_id, orphan.run_id, "rebuild-sweep")
            try:
                described = await client.get_workflow_handle(
                    knowledge_workflow_id(orphan.project_id)
                ).describe()
            except RPCError as exc:
                if exc.status != RPCStatusCode.NOT_FOUND:
                    continue
            else:
                temporal_run_id = getattr(described, "run_id", None)
                if temporal_run_id:
                    try:
                        await asyncio.to_thread(_record, sessions(), spec, temporal_run_id)
                        driven += 1
                    except Exception:  # noqa: S110 - one record failed: next round retries
                        pass
                continue
            if orphan.attempts >= MAX_START_ATTEMPTS:
                await asyncio.to_thread(_abandon_rebuild, orphan)
                continue
            await asyncio.to_thread(_note_rebuild_attempt, orphan)
            try:
                await start_run(
                    client,
                    sessions(),
                    spec,
                    with_search_attributes=True,
                    conflict=WorkflowIDConflictPolicy.FAIL,
                )
                driven += 1
            except PipelineRunning:
                continue
            except Exception:  # noqa: S112 - transient: retried next round
                continue
        return driven

    return await run_per_tenant_scoped(sessions(), "rebuild-sweep", _sweep)


def _orphan_rebuilds(cutoff: datetime) -> list[Any]:
    from sbam_api.temporal.repository import orphan_rebuilds

    with sessions()() as session:
        return orphan_rebuilds(session, cutoff)


def _note_rebuild_attempt(orphan: Any) -> None:
    from sbam_api.audit.repository import record

    with sessions()() as session:
        record(
            session, tenant_id=orphan.tenant_id, actor_id="SYSTEM", action="KNOWLEDGE_REBUILD_SWEPT",  # noqa: E501
            entity_type="project", entity_id=str(orphan.project_id), correlation_id="rebuild-sweep",
            after={"run_id": str(orphan.run_id), "attempt": orphan.attempts + 1},
        )  # fmt: skip
        session.commit()


def _abandon_rebuild(orphan: Any) -> None:
    from sbam_api.audit.repository import record
    from sbam_api.knowledge.models import KnowledgeVersion
    from sbam_api.knowledge.repository import KnowledgeVersionRepository
    from sbam_api.state_machine.service import TransitionCommand, apply_transition
    from sbam_contracts.state_machines import Actor

    ctx = TenantContext(orphan.tenant_id, orphan.project_id)
    with sessions()() as session:
        row = KnowledgeVersionRepository(session, ctx).by_run(orphan.run_id)
        if row is not None:
            apply_transition(
                session, ctx,
                TransitionCommand(
                    model=KnowledgeVersion, entity_id=row.id, event="build_failed", actor=Actor.SYSTEM,  # noqa: E501
                    actor_id="SYSTEM", correlation_id="rebuild-sweep",
                    idempotency_key=f"{orphan.run_id}:start_abandoned",
                ),
            )  # fmt: skip
        record(
            session, tenant_id=orphan.tenant_id, actor_id="SYSTEM", action="KNOWLEDGE_REBUILD_ABANDONED",  # noqa: E501
            entity_type="project", entity_id=str(orphan.project_id), correlation_id="rebuild-sweep",
            after={"run_id": str(orphan.run_id), "attempts": orphan.attempts},
            idempotency_key=f"{orphan.run_id}:start_abandoned",
        )  # fmt: skip
        session.commit()


async def start_orphan_regenerates(
    client: Client, older_than: timedelta = timedelta(minutes=2)
) -> int:
    """`start_orphans` for a resumed SOW regeneration (the pipeline resumes at the SOW stage).
    Swept tenant by tenant under routing (`run_per_tenant_scoped`)."""
    from sbam_api.knowledge.repository import KnowledgeVersionRepository
    from sbam_api.projects.repository import ProjectRepository
    from sbam_api.sow import regenerate as rg
    from sbam_api.temporal.service import PipelineRunning, _record, start_run
    from sbam_contracts.runs import pipeline_workflow_id
    from sbam_contracts.state_machines import KnowledgeVersionState
    from temporalio.common import WorkflowIDConflictPolicy

    cutoff = datetime.now(UTC) - older_than

    async def _sweep() -> int:
        candidates = await asyncio.to_thread(_orphan_regenerates, cutoff)
        driven = 0
        for orphan in candidates:

            def build_spec(orphan: Any = orphan) -> Any:  # bound now: it runs within this iteration
                ctx = TenantContext(orphan.tenant_id, orphan.project_id)
                with sessions()() as session:
                    project = ProjectRepository(session, TenantContext(orphan.tenant_id)).get(
                        orphan.project_id
                    )
                    ready = KnowledgeVersionRepository(session, ctx).in_state(
                        KnowledgeVersionState.READY
                    )
                    if project is None or not ready:
                        return None
                    spec = rg._spec(
                        _Actor(orphan.actor_id),
                        project,
                        ready[-1].id,
                        None,
                        "regenerate-sweep",
                        True,
                    )
                    # the committed id, not a fresh one (inputs are frozen)
                    import dataclasses

                    return dataclasses.replace(
                        spec, input=spec.input.model_copy(update={"run_id": orphan.run_id})
                    )

            spec = await asyncio.to_thread(build_spec)
            if spec is None:
                continue
            try:
                described = await client.get_workflow_handle(
                    pipeline_workflow_id(orphan.project_id)
                ).describe()
            except RPCError as exc:
                if exc.status != RPCStatusCode.NOT_FOUND:
                    continue
            else:
                temporal_run_id = getattr(described, "run_id", None)
                if temporal_run_id:
                    try:
                        await asyncio.to_thread(_record, sessions(), spec, temporal_run_id)
                        driven += 1
                    except Exception:  # noqa: S110 - one record failed: next round retries
                        pass
                continue
            if orphan.answers or orphan.attempts >= MAX_START_ATTEMPTS:
                # Answers are never stored for a re-drive (only their count is audited): starting
                # without them would silently drop the FDE's words, so the regenerate is abandoned
                # (project back to SOW_GENERATION_FAILED) and the FDE sends them again.
                await asyncio.to_thread(_abandon_regenerate, orphan)
                continue
            await asyncio.to_thread(_note_regenerate_attempt, orphan)
            try:
                await start_run(
                    client,
                    sessions(),
                    spec,
                    with_search_attributes=True,
                    conflict=WorkflowIDConflictPolicy.FAIL,
                )
                driven += 1
            except PipelineRunning:
                continue
            except Exception:  # noqa: S112 - transient: retried next round
                continue
        return driven

    return await run_per_tenant_scoped(sessions(), "regenerate-sweep", _sweep)


class _Actor:
    def __init__(self, actor_id: str) -> None:
        self.user_id = actor_id


def _orphan_regenerates(cutoff: datetime) -> list[Any]:
    from sbam_api.temporal.repository import orphan_regenerates

    with sessions()() as session:
        return orphan_regenerates(session, cutoff)


def _note_regenerate_attempt(orphan: Any) -> None:
    from sbam_api.audit.repository import record

    with sessions()() as session:
        record(
            session, tenant_id=orphan.tenant_id, actor_id="SYSTEM", action="SOW_REGENERATE_SWEPT",
            entity_type="project", entity_id=str(orphan.project_id), correlation_id="regenerate-sweep",  # noqa: E501
            after={"run_id": str(orphan.run_id), "attempt": orphan.attempts + 1},
        )  # fmt: skip
        session.commit()


def _abandon_regenerate(orphan: Any) -> None:
    from sbam_api.audit.repository import record
    from sbam_api.projects.models import Project
    from sbam_api.state_machine.service import TransitionCommand, apply_transition
    from sbam_contracts.state_machines import Actor

    ctx = TenantContext(orphan.tenant_id, orphan.project_id)
    with sessions()() as session:
        apply_transition(
            session, ctx,
            TransitionCommand(
                model=Project, entity_id=orphan.project_id, event="sow_generation_failed", actor=Actor.SYSTEM,  # noqa: E501
                actor_id="SYSTEM", correlation_id="regenerate-sweep",
                idempotency_key=f"{orphan.run_id}:start_abandoned",
            ),
        )  # fmt: skip
        record(
            session, tenant_id=orphan.tenant_id, actor_id="SYSTEM", action="SOW_REGENERATE_ABANDONED",  # noqa: E501
            entity_type="project", entity_id=str(orphan.project_id), correlation_id="regenerate-sweep",  # noqa: E501
            after={"run_id": str(orphan.run_id), "attempts": orphan.attempts},
            idempotency_key=f"{orphan.run_id}:start_abandoned",
        )  # fmt: skip
        session.commit()


# signal-writer kinds: committed audit action -> (signal name, signal model)
def _signal_kinds() -> dict[str, tuple[str, Any]]:
    from sbam_contracts.pipeline import Generate, RebuildSubSkills

    return {
        "GENERATE_REQUESTED": ("generate", Generate),
        "REBUILD_REQUESTED": ("rebuild_subskills", RebuildSubSkills),
    }


async def resend_orphan_signals(
    client: Client, older_than: timedelta = timedelta(minutes=2)
) -> int:
    """SIGNAL template sweep (isatvon generate / rebuild): a committed `*_REQUESTED` whose signal
    may
    never have arrived. The WORKFLOW decides: outcome `applied` => settled, nothing to do; `unseen`
    => re-send the SAME key (idempotent: the workflow dedupes on it), bounded by
    `MAX_START_ATTEMPTS`, then withdraw; `withdrawn` / `ignored` / gone => return the Sub-Skills
    still BUILDING to the state they left and settle. Never compensates on a guess: only after the
    workflow itself reports the signal had no effect. Swept tenant by tenant under routing
    (`run_per_tenant_scoped`)."""
    from sbam_api.pipeline import signals
    from sbam_contracts.runs import pipeline_workflow_id

    cutoff = datetime.now(UTC) - older_than

    async def _sweep() -> int:
        handled = 0
        for action, (signal_name, model) in _signal_kinds().items():
            for orphan in await asyncio.to_thread(_orphan_signals, action, cutoff):
                handle = client.get_workflow_handle(pipeline_workflow_id(orphan.project_id))
                try:
                    outcome = str(await handle.query("signal_outcome", orphan.signal_key))
                except RPCError as exc:
                    outcome = "gone" if exc.status == RPCStatusCode.NOT_FOUND else ""
                if not outcome:
                    continue  # Temporal unreachable (or no query here): unknown, next round
                if outcome == "applied":
                    await asyncio.to_thread(_settle_signal, orphan, "applied")
                    continue
                if outcome == "unseen" and orphan.attempts < MAX_START_ATTEMPTS:
                    await asyncio.to_thread(_note_signal_attempt, orphan)
                    try:
                        await handle.signal(
                            signal_name,
                            model(
                                sub_skill_ids=orphan.wanted or orphan.chosen,
                                idempotency_key=orphan.signal_key,
                                actor_id=orphan.actor_id,
                            ),
                        )
                        handled += 1
                    except RPCError:
                        pass
                    continue
                fate = await signals.settle(client, orphan.project_id, orphan.signal_key)
                if fate is signals.Fate.APPLIED:
                    await asyncio.to_thread(_settle_signal, orphan, "applied")
                elif fate is signals.Fate.NOT_APPLIED:
                    await asyncio.to_thread(_compensate_signal, orphan)
                    handled += 1
        return handled

    return await run_per_tenant_scoped(sessions(), "signal-sweep", _sweep)


def _orphan_signals(action: str, cutoff: datetime) -> list[Any]:
    from sbam_api.temporal.repository import orphan_signals

    with sessions()() as session:
        return orphan_signals(session, action, cutoff, timedelta(days=2))


def _note_signal_attempt(orphan: Any) -> None:
    from sbam_api.audit.repository import record

    with sessions()() as session:
        record(
            session, tenant_id=orphan.tenant_id, actor_id="SYSTEM", action=orphan.action + "_SWEPT",
            entity_type="workflow", entity_id=str(orphan.project_id), correlation_id="signal-sweep",
            after={"signal_key": orphan.signal_key, "attempt": orphan.attempts + 1},
        )  # fmt: skip
        session.commit()


def _settle_signal(orphan: Any, outcome: str) -> None:
    from sbam_api.audit.repository import record

    with sessions()() as session:
        record(
            session, tenant_id=orphan.tenant_id, actor_id="SYSTEM", action=orphan.action + "_SETTLED",  # noqa: E501
            entity_type="workflow", entity_id=str(orphan.project_id), correlation_id="signal-sweep",
            after={"signal_key": orphan.signal_key, "outcome": outcome},
        )  # fmt: skip
        session.commit()


def _compensate_signal(orphan: Any) -> None:
    """The workflow reported the signal had no effect: the Sub-Skills it moved to BUILDING return to
    VALID."""
    from sbam_api.isatvon.joined import RETURN_EVENT
    from sbam_api.isatvon.models import SubSkill
    from sbam_api.isatvon.repository import SubSkillRepository
    from sbam_api.state_machine.service import TransitionCommand, apply_transition
    from sbam_contracts.state_machines import Actor

    ctx = TenantContext(orphan.tenant_id, orphan.project_id)
    with sessions()() as session:
        for sub_id in orphan.chosen:
            row = SubSkillRepository(session, ctx).get(sub_id)
            if row is None or row.state != "BUILDING":
                continue
            apply_transition(
                session, ctx,
                TransitionCommand(
                    model=SubSkill, entity_id=sub_id, event=RETURN_EVENT[orphan.prior.get(str(sub_id), "VALID")], actor=Actor.SYSTEM,  # noqa: E501
                    actor_id="SYSTEM", correlation_id="signal-sweep",
                    idempotency_key=f"{orphan.signal_key}:signal_withdrawn:{sub_id}",
                ),
            )  # fmt: skip
        session.commit()
    _settle_signal(orphan, "withdrawn")


# --- COMMIT-FIRST IRREVERSIBLE-DECISION sweep (builds accept / reject of a held ISATVON patch) ---
def _orphan_decisions(cutoff: datetime) -> list[Any]:
    from sbam_api.temporal.repository import orphan_decisions

    with sessions()() as session:
        return orphan_decisions(session, cutoff, timedelta(days=2))


def _decision_note(orphan: Any, action: str, **extra: Any) -> None:
    from sbam_api.audit.repository import record

    with sessions()() as session:
        record(
            session,
            tenant_id=orphan.tenant_id,
            actor_id="SYSTEM",
            action=action,
            entity_type="sub_skill",
            entity_id=str(orphan.sub_skill_id),
            correlation_id="decision-sweep",
            after={"key": orphan.key, "decision": orphan.action, **extra},
        )
        session.commit()


async def _build_state(client: Client, sub_skill_id: UUID) -> tuple[str | None, Any]:
    """(newest build id, its status); status None = it cannot answer. Raises if Temporal is down."""
    from sbam_api.builds.service import build_status, latest_build_id

    build_id = await latest_build_id(client, sub_skill_id)
    return build_id, (await build_status(client, build_id) if build_id else None)


async def resend_orphan_decisions(
    client: Client, older_than: timedelta = timedelta(minutes=2)
) -> int:
    """COMMIT-FIRST IRREVERSIBLE-DECISION sweep. The DECISION (committed `ISATVON_PATCH_*` audit)
    is the source of truth and is never rolled back; only delivery of its `retry` signal is retried.
    The BUILD workflow decides: key in `retry_keys` => settled; build still waiting => re-send the
    SAME key (idempotent), bounded by `MAX_START_ATTEMPTS`; exhausted, or the build no longer
    waits => audit `SIGNAL_ABANDONED` (no rollback; a re-press re-enters on the same key). Swept
    tenant by tenant under routing (`run_per_tenant_scoped`)."""
    from sbam_contracts.build import RETRY_SIGNAL, SubSkillRetry

    cutoff = datetime.now(UTC) - older_than

    async def _sweep() -> int:
        handled = 0
        for orphan in await asyncio.to_thread(_orphan_decisions, cutoff):
            try:
                build_id, status = await _build_state(client, orphan.sub_skill_id)
            except Exception:  # noqa: S112 - Temporal unreachable: unknown, next round
                continue
            if status is not None and orphan.key in status.retry_keys:
                await asyncio.to_thread(
                    _decision_note, orphan, "PATCH_DECISION_SETTLED", outcome="applied"
                )
                continue
            waiting = status is not None and status.waiting_for_retry
            if build_id and waiting and orphan.attempts < MAX_START_ATTEMPTS:
                attempt = orphan.attempts + 1
                await asyncio.to_thread(
                    _decision_note, orphan, "PATCH_DECISION_SWEPT", attempt=attempt
                )
                retry = SubSkillRetry(
                    reason=orphan.reason or "ISATVON patch decision",
                    idempotency_key=orphan.key,
                    actor_id=orphan.actor_id,
                )
                try:
                    await client.get_workflow_handle(build_id).signal(RETRY_SIGNAL, retry)
                    handled += 1
                except RPCError:
                    pass  # counted as an attempt; the next round asks the workflow again
                continue
            if status is None and build_id:
                continue  # cannot tell yet
            why = "attempts exhausted" if waiting else "build no longer waiting"
            await asyncio.to_thread(_decision_note, orphan, "SIGNAL_ABANDONED", reason=why)
            handled += 1
        return handled

    return await run_per_tenant_scoped(sessions(), "decision-sweep", _sweep)


# --- START sweep for isatvon regenerate (Macro / Sub-Skill) ---
def _orphan_isatvon_regenerates(cutoff: datetime) -> list[Any]:
    from sbam_api.temporal.repository import orphan_isatvon_regenerates

    with sessions()() as session:
        return orphan_isatvon_regenerates(session, cutoff)


def _regen_note(orphan: Any, action: str, **extra: Any) -> None:
    from sbam_api.audit.repository import record

    with sessions()() as session:
        record(
            session,
            tenant_id=orphan.tenant_id,
            actor_id="SYSTEM",
            action=action,
            entity_type="macro_skill",
            entity_id=str(orphan.macro_id),
            correlation_id="isatvon-regenerate-sweep",
            after={"run_id": str(orphan.run_id), **extra},
        )
        session.commit()


async def start_orphan_isatvon_regenerates(
    client: Client, older_than: timedelta = timedelta(minutes=2)
) -> int:
    """START sweep: a committed `ISATVON_REGENERATE_STARTED` with no run row. NOT_FOUND on the
    deterministic id => start with the committed run id (`conflict=FAIL`); an execution exists =>
    link it. Bounded by `MAX_START_ATTEMPTS`, then `ISATVON_REGENERATE_ABANDONED` (nothing to
    compensate: the API moved no state). A request that carried a hint is abandoned at once: only
    its length was audited, so the sweep cannot start it with the same input. Swept tenant by
    tenant under routing (`run_per_tenant_scoped`)."""
    from sbam_api.isatvon.regenerate import regenerate_spec
    from sbam_api.temporal.service import PipelineRunning, _record, start_run
    from sbam_contracts.isatvon_workbench import regenerate_workflow_id
    from temporalio.common import WorkflowIDConflictPolicy

    cutoff = datetime.now(UTC) - older_than

    async def _sweep() -> int:
        driven = 0
        for orphan in await asyncio.to_thread(_orphan_isatvon_regenerates, cutoff):
            spec = regenerate_spec(
                orphan.tenant_id,
                orphan.project_id,
                orphan.workflow_id,
                orphan.macro_id,
                orphan.sub_id,
                None,
                "isatvon-regenerate-sweep",
                orphan.actor_id,
                orphan.run_id,
            )
            handle = client.get_workflow_handle(regenerate_workflow_id(orphan.macro_id))
            try:
                described = await handle.describe()
            except RPCError as exc:
                if exc.status != RPCStatusCode.NOT_FOUND:
                    continue  # unknown: next round
            else:
                temporal_run_id = getattr(described, "run_id", None)
                if temporal_run_id:
                    await asyncio.to_thread(_record, sessions(), spec, temporal_run_id)
                    driven += 1
                continue
            if orphan.hint_chars or orphan.attempts >= MAX_START_ATTEMPTS:
                why = "hint cannot be replayed" if orphan.hint_chars else "attempts exhausted"
                await asyncio.to_thread(
                    _regen_note, orphan, "ISATVON_REGENERATE_ABANDONED", reason=why
                )
                continue
            attempt = orphan.attempts + 1
            await asyncio.to_thread(
                _regen_note, orphan, "ISATVON_REGENERATE_SWEPT", attempt=attempt
            )
            try:
                conflict = WorkflowIDConflictPolicy.FAIL
                await start_run(
                    client, sessions(), spec, with_search_attributes=True, conflict=conflict
                )
                driven += 1
            except PipelineRunning:
                continue
            except Exception:  # noqa: S112 - rejected/unreachable: counted, retried next round
                continue
        return driven

    return await run_per_tenant_scoped(sessions(), "isatvon-regenerate-sweep", _sweep)


# --- Request-change notes left PROCESSING by a crash between the commit and the outcome ---
def _orphan_notes(cutoff: datetime) -> list[Any]:
    from sbam_api.temporal.repository import orphan_notes

    with sessions()() as session:
        return orphan_notes(session, cutoff)


def _park_note(orphan: Any) -> None:
    from sbam_api.request_change import notes
    from sbam_contracts.request_change import ChangeNoteStatus

    with sessions()() as session:
        notes.record_outcome(
            session,
            tenant_id=orphan.tenant_id,
            workflow_id=orphan.workflow_id,
            note_id=orphan.note_id,
            status=ChangeNoteStatus.PARKED,
            reason="The request was interrupted; send the note again.",
            correlation_id="note-sweep",
            actor_id="SYSTEM",
        )
        session.commit()


async def park_orphan_notes(client: Client, older_than: timedelta = timedelta(minutes=10)) -> int:
    """A committed note with no outcome whose apply workflow is not running is PARKED (the first
    outcome wins, so a late workflow outcome is never overwritten). Nothing is started: the start
    depends on the live build, so the FDE re-sends. A running workflow is left alone. Swept tenant
    by tenant under routing (`run_per_tenant_scoped`)."""
    from sbam_contracts.request_change import request_change_workflow_id
    from temporalio.client import WorkflowExecutionStatus

    cutoff = datetime.now(UTC) - older_than

    async def _sweep() -> int:
        parked = 0
        for orphan in await asyncio.to_thread(_orphan_notes, cutoff):
            handle = client.get_workflow_handle(request_change_workflow_id(orphan.workflow_id))
            try:
                described = await handle.describe()
                if described.status == WorkflowExecutionStatus.RUNNING:
                    continue
            except RPCError as exc:
                if exc.status != RPCStatusCode.NOT_FOUND:
                    continue  # unknown: next round
            await asyncio.to_thread(_park_note, orphan)
            parked += 1
        return parked

    return await run_per_tenant_scoped(sessions(), "note-sweep", _sweep)


# --- PATCH version opened from change notes: re-drive the idempotent pipeline REPLACE ---
def _orphan_new_versions(cutoff: datetime) -> list[Any]:
    from sbam_api.temporal.repository import orphan_new_versions

    with sessions()() as session:
        return orphan_new_versions(session, cutoff)


def _new_version_note(orphan: Any, action: str, **extra: Any) -> None:
    from sbam_api.audit.repository import record

    with sessions()() as session:
        record(
            session,
            tenant_id=orphan.tenant_id,
            actor_id="SYSTEM",
            action=action,
            entity_type="workflow",
            entity_id=str(orphan.workflow_id),
            correlation_id="new-version-sweep",
            after={"run_id": str(orphan.run_id), **extra},
        )
        session.commit()


def _recorded(orphan: Any, temporal_run_id: str) -> bool:
    """True when this execution already has a run row (it is an OLDER pipeline run, not ours)."""
    from sbam_contracts.runs import pipeline_workflow_id

    ctx = TenantContext(orphan.tenant_id, orphan.project_id)
    with sessions()() as session:
        found = TemporalRunRepository(session, ctx).find(
            pipeline_workflow_id(orphan.project_id), temporal_run_id
        )
        return found is not None


def _abandon_new_version(orphan: Any) -> None:
    """Bounded re-drives are spent. The patch is NOT rolled back (no event reverses it): the
    Sub-Skills the command moved to BUILDING return to VALID (`build_aborted`), so the open-patch
    flow (`patch/generate`, #990) is the FDE's recovery; the Workflow stays BUILDING for the patch
    and the notes stay REBUILDING."""
    from sbam_api.audit.repository import record
    from sbam_api.isatvon.models import SubSkill
    from sbam_api.isatvon.repository import SubSkillRepository
    from sbam_api.state_machine.service import TransitionCommand, apply_transition
    from sbam_contracts.state_machines import Actor

    ctx = TenantContext(orphan.tenant_id, orphan.project_id)
    with sessions()() as session:
        for sub_id in orphan.build:
            row = SubSkillRepository(session, ctx).get(sub_id)
            if row is None or row.state != "BUILDING":
                continue
            apply_transition(
                session,
                ctx,
                TransitionCommand(
                    model=SubSkill,
                    entity_id=sub_id,
                    event="build_aborted",
                    actor=Actor.SYSTEM,
                    actor_id="SYSTEM",
                    correlation_id="new-version-sweep",
                    idempotency_key=f"{orphan.run_id}:patch_abandoned:{sub_id}",
                ),
            )
        record(
            session,
            tenant_id=orphan.tenant_id,
            actor_id="SYSTEM",
            action=orphan.action + "_ABANDONED",
            entity_type="workflow",
            entity_id=str(orphan.workflow_id),
            correlation_id="new-version-sweep",
            after={"run_id": str(orphan.run_id), "attempts": orphan.attempts},
            idempotency_key=f"{orphan.run_id}:patch_abandoned",
        )
        session.commit()


async def redrive_orphan_new_versions(
    client: Client, older_than: timedelta = timedelta(minutes=2)
) -> int:
    """Re-drives the SAME idempotent replace of a committed PATCH version whose pipeline was never
    started: ONE start under the deterministic id with `TERMINATE_EXISTING` (never an API-side
    terminate then a separate start). A running execution with no run row is OURS (link it); a
    recorded one is the older run the replace is meant to end. Bounded by `MAX_START_ATTEMPTS`,
    then abandoned (see above). Swept tenant by tenant under routing (`run_per_tenant_scoped`)."""
    from sbam_api.pipeline.service import pipeline_spec
    from sbam_api.request_change.new_version import pipeline_input_for
    from sbam_api.temporal.service import _record, start_run
    from sbam_contracts.runs import pipeline_workflow_id
    from temporalio.common import WorkflowIDConflictPolicy

    cutoff = datetime.now(UTC) - older_than

    async def _sweep() -> int:
        driven = 0
        for orphan in await asyncio.to_thread(_orphan_new_versions, cutoff):
            spec = pipeline_spec(
                pipeline_input_for(
                    orphan.tenant_id,
                    orphan.project_id,
                    orphan.workflow_id,
                    orphan.run_id,
                    "new-version-sweep",
                    orphan.actor_id,
                    orphan.key,
                    orphan.build,
                    orphan.certified,
                )
            )
            handle = client.get_workflow_handle(pipeline_workflow_id(orphan.project_id))
            try:
                described = await handle.describe()
            except RPCError as exc:
                if exc.status != RPCStatusCode.NOT_FOUND:
                    continue  # unknown: next round
            else:
                temporal_run_id = getattr(described, "run_id", None)
                running = getattr(described, "status", None) == WorkflowExecutionStatus.RUNNING
                if (
                    running
                    and temporal_run_id
                    and not await asyncio.to_thread(_recorded, orphan, temporal_run_id)
                ):
                    await asyncio.to_thread(_record, sessions(), spec, temporal_run_id)
                    driven += 1
                    continue
            if orphan.attempts >= MAX_START_ATTEMPTS:
                await asyncio.to_thread(_abandon_new_version, orphan)
                continue
            attempt = orphan.attempts + 1
            await asyncio.to_thread(
                _new_version_note, orphan, orphan.action + "_SWEPT", attempt=attempt
            )
            try:
                policy = WorkflowIDConflictPolicy.TERMINATE_EXISTING
                await start_run(client, sessions(), spec, conflict=policy)
                driven += 1
            except Exception:  # noqa: S112 - rejected/unreachable: counted, retried next round
                continue
        return driven

    return await run_per_tenant_scoped(sessions(), "new-version-sweep", _sweep)
