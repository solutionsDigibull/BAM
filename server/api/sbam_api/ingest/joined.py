# ruff: noqa: E501
"""The document access link on the joined command (FDE role, tenant-context lease).

Issuing a download link writes an audit row, so it is a command: a revoked session can no longer mint
one. The route is a GET, and an archived project may still be READ, so the in-transaction guard is the
assignment only (`require_assigned_fde`: member FOR SHARE), not the archived check. Not mounted by
default (`app.state.joined_commands`)."""

import uuid
from collections.abc import Sequence

from sbam_contracts.documents import DocumentAccess, DocumentOut
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.ingest import access, retention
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
