# ruff: noqa: E501
"""The document access link on the joined command (FDE role, tenant-context lease).

Issuing a download link writes an audit row, so it is a command: a revoked session can no longer mint
one. The route is a GET, and an archived project may still be READ, so the in-transaction guard is the
assignment only (`require_assigned_fde`: member FOR SHARE), not the archived check. Not mounted by
default (`app.state.joined_commands`)."""

import uuid
from collections.abc import Awaitable, Callable, Sequence

from sbam_contracts.documents import DocumentAccess, DocumentOut, UploadRequest, UploadToken
from sbam_contracts.runs import Run
from sqlalchemy.orm import Session, sessionmaker
from temporalio.client import Client

from sbam_api.audit.repository import record
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.db.repository import TenantContext
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.ingest import access, retention, service
from sbam_api.ingest.models import Document, DocumentVersion
from sbam_api.ingest.retention import DocumentUsage
from sbam_api.projects.joined import require_assigned_fde, require_fde_active


def issue_access_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    secret: str | None,
    key: str | None,
) -> DocumentAccess:
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> DocumentAccess:
        require_assigned_fde(session, user, project_id)
        with operation_correlation(operation):
            return access.apply_issue_access(session, user, project_id, document_id, secret)

    return run_joined(
        runtime,
        user,
        business,
        command="document_access_issue",
        payload=[str(project_id), str(document_id)],
        key=operation,
        role=SessionRole.FDE,
    )


def delete_document_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    usage: DocumentUsage,
    key: str | None,
) -> None:
    """Soft delete (starts the retention clock). A command: a revoked session can no longer delete. The
    assignment and the active project are re-verified IN the transaction (member FOR SHARE, then project
    FOR SHARE); the existing service function ends with `session.commit()`, adapted to a flush."""
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> None:
        require_fde_active(session, user, project_id)
        with operation_correlation(operation):
            retention.delete_document(session, user, project_id, document_id, usage)

    run_joined(
        runtime,
        user,
        business,
        command="document_delete",
        payload=[str(project_id), str(document_id)],
        key=operation,
        role=SessionRole.FDE,
        commit_as_flush=True,
    )


def restore_document_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    key: str | None,
) -> DocumentOut:
    """Restore inside the retention window. The Temporal hand-off of the restored files stays best effort in
    the route, AFTER this commit (a restore that cannot start its scan still stands)."""
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> DocumentOut:
        require_fde_active(session, user, project_id)
        with operation_correlation(operation):
            return retention.restore_document(session, user, project_id, document_id)

    return run_joined(
        runtime,
        user,
        business,
        command="document_restore",
        payload=[str(project_id), str(document_id)],
        key=operation,
        role=SessionRole.FDE,
        commit_as_flush=True,
    )


def retry_document_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    usage: DocumentUsage,
    key: str | None,
) -> retention.RetryResult:
    """Put the failed versions back to SCANNING. The same key again is the service's own `replayed` result
    (and the journal's REPLAY for an identical command); starting the ingestion runs stays in the route,
    AFTER this commit."""
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> retention.RetryResult:
        require_fde_active(session, user, project_id)
        with operation_correlation(operation):
            return retention.retry_document(session, user, project_id, document_id, usage, key)

    return run_joined(
        runtime,
        user,
        business,
        command="document_retry",
        payload=[str(project_id), str(document_id)],
        key=operation,
        role=SessionRole.FDE,
        commit_as_flush=True,
    )


def undo_retry_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    version_ids: Sequence[uuid.UUID],
) -> None:
    """Compensation when Temporal could not start the run: the versions go back to a retryable failed state.
    Its own command (fresh operation id) under the same caller, so a session revoked in between cannot
    write it either; the versions then stay SCANNING and the stale-ingestion sweep recovers them."""
    operation = "op-" + uuid.uuid4().hex

    def business(session: Session) -> None:
        require_assigned_fde(session, user, project_id)
        with operation_correlation(operation):
            retention.undo_retry(session, user, project_id, version_ids)

    run_joined(
        runtime,
        user,
        business,
        command="document_retry_undo",
        payload=[str(project_id), *[str(v) for v in version_ids]],
        key=operation,
        role=SessionRole.FDE,
        commit_as_flush=True,
    )


async def rescore_via_runtime(
    runtime: JoinedCommandRuntime,
    sessions: sessionmaker[Session],
    get_client: Callable[[], Awaitable[Client]],
    user: CurrentUser,
    project_id: uuid.UUID,
    key: str | None,
    *,
    with_search_attributes: bool = True,
) -> Run:  # fmt: skip
    """START template for the relevance rescore (advice only: it moves no document and no business state).
    The run id is generated BEFORE the commit; ONE joined command (FDE) verifies the assignment and the goal and
    commits the `RELEVANCE_RESCORE_REQUESTED` audit (who asked, the run id) with the lease and the journal. The
    workflow then starts OUTSIDE the lock under its deterministic id with `TERMINATE_EXISTING` (the latest goal
    wins: terminate-and-start is ONE Temporal call). A refused start leaves only the audit: nothing is stuck and
    nothing needs compensating, the FDE presses again (a new key)."""
    import asyncio

    from temporalio.common import WorkflowIDConflictPolicy

    from sbam_api.audit.repository import record
    from sbam_api.core.ids import uuid7
    from sbam_api.core.logging import correlation_id_var
    from sbam_api.ingest import relevance
    from sbam_api.pipeline.service import TemporalUnavailable
    from sbam_api.projects.models import Project
    from sbam_api.projects.repository import ProjectRepository
    from sbam_api.temporal.client import OrchestratorUnavailable
    from sbam_api.temporal.service import start_run

    correlation_id = correlation_id_var.get() or str(uuid7())
    operation = key or "op-" + uuid.uuid4().hex
    run_id = uuid7()
    ctx = user.context(project_id)

    def commit(session: Session) -> None:
        require_assigned_fde(session, user, project_id)
        project: Project | None = ProjectRepository(session, user.context()).get(project_id)
        if project is None or not project.goal:
            raise relevance.no_goal()
        with operation_correlation(operation):
            record(
                session, tenant_id=ctx.tenant_id, actor_id=str(user.user_id), action="RELEVANCE_RESCORE_REQUESTED",
                entity_type="project", entity_id=str(project_id), correlation_id=correlation_id,
                after={"run_id": str(run_id)},
            )  # fmt: skip

    await asyncio.to_thread(
        run_joined, runtime, user, commit,
        command="documents_relevance_rescore", payload=[str(project_id)], key=operation, role=SessionRole.FDE,
    )  # fmt: skip
    spec = relevance.rescore_spec(ctx.tenant_id, project_id, run_id, correlation_id)
    try:
        client = await get_client()
        return await start_run(
            client, sessions, spec, with_search_attributes=with_search_attributes,
            conflict=WorkflowIDConflictPolicy.TERMINATE_EXISTING,
        )  # fmt: skip
    except OrchestratorUnavailable:
        raise TemporalUnavailable() from None


def request_upload_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: UploadRequest,
    secret: str,
    tus_endpoint: str,
    key: str | None,
) -> UploadToken:
    """Announce 1..20 files: the reservations + their audit rows are one command (FDE, project active and
    assigned re-verified under member/project FOR SHARE). The upload-slot advisory lock serializes the
    20-file check per project inside this transaction. A request that accepts nothing commits ONLY its
    rejection audit + journal and then raises the precise refusal (commit_state stays `yes`)."""
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> UploadToken | ApiError:
        require_fde_active(session, user, project_id)
        with operation_correlation(operation):
            return service.apply_request_upload(
                session, user, project_id, body, secret, tus_endpoint
            )

    outcome = run_joined(
        runtime,
        user,
        business,
        command="upload_request",
        payload=[str(project_id), [[f.name, f.size] for f in body.files]],
        key=operation,
        role=SessionRole.FDE,
        commit_as_flush=True,
    )
    if isinstance(outcome, ApiError):
        raise outcome
    return outcome


def document_downloaded_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    role: SessionRole,
    key: str | None,
) -> tuple[Document, DocumentVersion]:
    """The DOCUMENT_DOWNLOADED audit row for a signed-link download (#895's consuming side).
    The router has already verified the link's signature, tenancy and the holder's current project
    access (admin bypass included) before this runs: that is the real authorization, not re-checked
    here. The only Bar-2 concern is a revoked session still being able to write the audit row, which
    `runtime.open`'s liveness check closes. `role` must match which of the router's two authorization
    paths actually let this caller through (FDE for project membership, ADMIN for the
    sbam-admin/super-admin bypass) - `run_joined` hard-checks `role.value in user.roles`, so the wrong
    one here is a 503, not a silent downgrade."""
    operation = key or "op-" + uuid.uuid4().hex
    ctx = TenantContext(tenant_id, project_id)

    def business(session: Session) -> tuple[Document, DocumentVersion]:
        with operation_correlation(operation):
            document, version = access.released_document(session, ctx, document_id)
            record(
                session,
                tenant_id=tenant_id,
                actor_id=str(user.user_id),
                action="DOCUMENT_DOWNLOADED",
                entity_type="document",
                entity_id=str(document.id),
                after={"project_id": str(project_id), "title": document.title},
                correlation_id=operation,
            )
            return document, version

    return run_joined(
        runtime,
        user,
        business,
        command="document_downloaded",
        payload=[str(project_id), str(document_id)],
        key=operation,
        role=role,
    )
