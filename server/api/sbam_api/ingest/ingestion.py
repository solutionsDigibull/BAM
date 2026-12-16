"""Hand a registered document version to Temporal (E4.2-T10).

`DocumentIngestion` is started with the id `ingest-<document_version_id>`, so starting twice finds
the same execution. If Temporal is down the version stays UPLOADED with `ingestion_started_at`
empty and the upload still succeeds. The next upload of that project, and the start of processing
(#69), start the ones that are waiting, and the pipeline's own ingest step covers the rest.
"""

import asyncio
import logging
import uuid
from contextlib import nullcontext
from datetime import datetime

from sbam_contracts.documents import DOCUMENT_INGESTION
from sbam_contracts.pipeline import StageRef
from sbam_contracts.runs import Run, SubjectType, TaskQueue, ingest_workflow_id
from sqlalchemy.orm import Session, sessionmaker
from temporalio.client import Client

from sbam_api.core.conventions import ApiError
from sbam_api.db.base import utcnow
from sbam_api.db.repository import TenantContext
from sbam_api.db.routing import RoutedSessions, worker_tenant_scope
from sbam_api.ingest.repository import DocumentVersionRepository, waiting_for_ingestion
from sbam_api.temporal.service import StartSpec, start_run
from sbam_api.tenancy.principal_sessions import PrincipalPurpose

log = logging.getLogger("sbam_api.ingest")
STAGE = "ingest"


async def start_ingestion(
    client: Client,
    sessions: sessionmaker[Session],
    ctx: TenantContext,
    version_id: uuid.UUID,
    correlation_id: str,
    *,
    with_search_attributes: bool = True,
) -> bool:
    """True when the workflow is running for this version. False = Temporal unavailable."""
    run = await start_ingestion_run(
        client, sessions, ctx, version_id, correlation_id,
        with_search_attributes=with_search_attributes,
    )  # fmt: skip
    return run is not None


async def start_ingestion_run(
    client: Client,
    sessions: sessionmaker[Session],
    ctx: TenantContext,
    version_id: uuid.UUID,
    correlation_id: str,
    *,
    with_search_attributes: bool = True,
) -> Run | None:
    """The run started (or found running) for this version; None = Temporal is unavailable."""
    if ctx.project_id is None:
        raise ValueError("ingestion needs a project")
    # Run identity = the durable LOGICAL start intent: the same (version, prior recorded runs)
    # always yields the same run id, so a retry after an unknown outcome reuses the grant; only a
    # start that was recorded (a genuine new execution, e.g. after a restore) yields a new id and
    # so a new grant. Never a fresh grant merely because the previous outcome is unknown (A4).
    run_id = await asyncio.to_thread(_start_intent_run_id, sessions, ctx, version_id)
    if not await asyncio.to_thread(_mint_start_grant, sessions, ctx, version_id, run_id):
        # no authority for this start (tenant/project not active, no fence): nothing started
        return None
    spec = StartSpec(
        workflow=DOCUMENT_INGESTION,
        workflow_id=ingest_workflow_id(version_id),
        queue=TaskQueue.INGEST,
        subject_type=SubjectType.DOCUMENT_VERSION,
        subject_id=version_id,
        stage=STAGE,
        input=StageRef(
            tenant_id=ctx.tenant_id,
            project_id=ctx.project_id,
            run_id=run_id,
            correlation_id=correlation_id,
            ref_id=version_id,
        ),
    )
    try:
        run = await start_run(client, sessions, spec, with_search_attributes=with_search_attributes)
    except ApiError as exc:  # Temporal down (503): the version waits, the upload stands
        log.warning("ingestion not started yet: %s", exc.code)
        return None
    await asyncio.to_thread(_mark_started, sessions, ctx, version_id, utcnow())
    return run


INGEST_RUN_NS = uuid.UUID("5b3f0d52-6f1e-4c0a-9a34-2f6b7d8e1c01")
INGEST_MAX_SECONDS = 6 * 3600  # the `ingest_version` scope maximum (job_system_scopes)


def _start_intent_run_id(
    sessions: sessionmaker[Session], ctx: TenantContext, version_id: uuid.UUID
) -> uuid.UUID:
    from sqlalchemy import func, select  # noqa: TID251 - tenant-pinned count (ctx.tenant_id)

    from sbam_api.temporal.models import TemporalRun

    with sessions() as session:
        recorded = session.scalar(
            select(func.count())
            .select_from(TemporalRun)
            .where(
                TemporalRun.tenant_id == ctx.tenant_id,
                TemporalRun.subject_type == SubjectType.DOCUMENT_VERSION.value,
                TemporalRun.subject_id == version_id,
            )
        )
    return uuid.uuid5(INGEST_RUN_NS, f"{version_id}:{recorded or 0}")


def _mint_start_grant(
    sessions: sessionmaker[Session], ctx: TenantContext, version_id: uuid.UUID, run_id: uuid.UUID
) -> bool:
    """Routed only: the system-start grant (`mint_system_job_grant_v1`, scope `ingest_version`,
    recovery-fenced) for this start. Not routed (development) there are no grants. A refusal
    (revoked/expired project, tenant suspended, no fence) starts nothing.
    """
    if not isinstance(sessions, RoutedSessions):
        return True
    from sqlalchemy.exc import DBAPIError

    from sbam_api.core.job_command import JobRefusedError
    from sbam_api.core.job_grants import mint_system_grant

    session = sessions.for_tenant(ctx.tenant_id, PrincipalPurpose.JOB)
    try:
        mint_system_grant(
            session,
            ctx.tenant_id,
            "ingest_version",
            ctx.project_id,
            ingest_workflow_id(version_id),
            str(run_id),
            INGEST_MAX_SECONDS,
        )
        session.commit()
        return True
    except (DBAPIError, JobRefusedError):
        session.rollback()
        log.warning("ingestion start refused: no system authority")
        return False
    finally:
        session.close()


def _mark_started(
    sessions: sessionmaker[Session], ctx: TenantContext, version_id: uuid.UUID, at: datetime
) -> None:
    with sessions() as session:
        version = DocumentVersionRepository(session, ctx).get(version_id)
        if version is not None and version.ingestion_started_at is None:
            version.ingestion_started_at = at
            session.commit()


async def start_waiting(
    client: Client,
    sessions: sessionmaker[Session],
    ctx: TenantContext,
    correlation_id: str,
    *,
    with_search_attributes: bool = True,
) -> int:
    """Start every version of this project still waiting; stops at the first failure."""
    waiting = await asyncio.to_thread(_waiting_ids, sessions, ctx)
    started = 0
    for version_id in waiting:
        ok = await start_ingestion(
            client, sessions, ctx, version_id, correlation_id,
            with_search_attributes=with_search_attributes,
        )  # fmt: skip
        if not ok:
            break
        started += 1
    return started


def _waiting_ids(sessions: sessionmaker[Session], ctx: TenantContext) -> list[uuid.UUID]:
    with sessions() as session:
        return [v.id for v in DocumentVersionRepository(session, ctx).waiting_to_start()]


async def start_stale_waiting(
    client: Client,
    sessions: sessionmaker[Session],
    before: datetime,
    limit: int = 50,
    *,
    with_search_attributes: bool = True,
) -> tuple[int, int]:
    """(started, failed) for versions of any project that waited since before `before`: the sweep
    behind `StartWaitingIngestions`, so a restored or Temporal-outage document never depends on
    the next upload to get going. Starting is idempotent (the workflow id names the version)."""
    started = failed = 0
    # Routed: no cross-tenant identity exists, so the sweep visits each bound tenant on that
    # tenant's own JOB login (RLS confines read and writes); not routed: one pass as before.
    scopes: list[uuid.UUID | None] = (
        list(sessions.job_tenants()) if isinstance(sessions, RoutedSessions) else [None]
    )
    for scope in scopes:
        with worker_tenant_scope(scope) if scope is not None else nullcontext():
            one = await _sweep_scope(client, sessions, before, limit, with_search_attributes)
        started, failed = started + one[0], failed + one[1]
    return started, failed


async def _sweep_scope(
    client: Client,
    sessions: sessionmaker[Session],
    before: datetime,
    limit: int,
    with_search_attributes: bool,
) -> tuple[int, int]:
    waiting = await asyncio.to_thread(_stale_waiting, sessions, before, limit)
    started = failed = 0
    for tenant_id, project_id, version_id in waiting:
        run = await start_ingestion_run(
            client,
            sessions,
            TenantContext(tenant_id, project_id),
            version_id,
            f"sweep-{version_id}",
            with_search_attributes=with_search_attributes,
        )
        if run is None:
            failed += 1
            await asyncio.to_thread(
                _defer, sessions, TenantContext(tenant_id, project_id), version_id
            )
        else:
            started += 1
    return started, failed


def _defer(sessions: sessionmaker[Session], ctx: TenantContext, version_id: uuid.UUID) -> None:
    """Touch a version whose start failed: the sweep takes the longest-untouched first, so a start
    that keeps failing waits a full grace period behind every other instead of starving them."""
    with sessions() as session:
        version = DocumentVersionRepository(session, ctx).get(version_id)
        if version is not None:
            version.updated_at = utcnow()
            session.commit()


def _stale_waiting(
    sessions: sessionmaker[Session], before: datetime, limit: int
) -> list[tuple[uuid.UUID, uuid.UUID, uuid.UUID]]:
    with sessions() as session:
        return waiting_for_ingestion(session, before, limit)
