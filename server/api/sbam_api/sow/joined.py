# ruff: noqa: E501
"""SOW writers on the joined command (FDE role, tenant-context lease): save an edited SOW version and start a
new version (scope change). The assignment is re-verified IN the transaction (member FOR SHARE); the existing
service functions end with one `session.commit()`, adapted to a flush so the command owns the single commit
with the audit row, lease and journal. Not mounted by default (`app.state.joined_commands`)."""

import uuid
from typing import Any

from sbam_contracts.sow_api import SowNewVersionRequest, SowSaveRequest
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects.joined import require_assigned_fde
from sbam_api.sow import versions
from sbam_api.sow.new_version import start_new_version
from sbam_api.storage.base import StorageBackend


def _run(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    command: str,
    payload: list[Any],
    key: str | None,
    work: Any,
) -> Any:
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> Any:
        require_assigned_fde(session, user, project_id)
        with operation_correlation(operation):
            return work(session, operation)

    return run_joined(
        runtime,
        user,
        business,
        command=command,
        payload=payload,
        key=operation,
        role=SessionRole.FDE,
        commit_as_flush=True,
    )


def save_version_via_runtime(
    runtime: JoinedCommandRuntime,
    storage: StorageBackend,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: SowSaveRequest,
    if_match: str | None,
    key: str | None,
) -> versions.Saved:
    return _run(  # type: ignore[no-any-return]
        runtime, user, project_id, "sow_version_save",
        [str(project_id), body.model_dump(mode="json"), if_match], key,
        lambda s, op: versions.save(s, storage, user, project_id, body, if_match, op),
    )  # fmt: skip


def new_version_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: SowNewVersionRequest,
    key: str | None,
) -> versions.Saved:
    return _run(  # type: ignore[no-any-return]
        runtime, user, project_id, "sow_new_version",
        [str(project_id), body.model_dump(mode="json")], key,
        lambda s, op: start_new_version(s, user, project_id, body, op),
    )  # fmt: skip


async def approve_via_runtime(
    runtime: JoinedCommandRuntime,
    sessions: Any,
    get_client: Any,
    user: CurrentUser,
    project_id: uuid.UUID,
    number: int,
    body: Any,
    key: str | None,
    *,
    with_search_attributes: bool = True,
) -> Any:
    """Approve = the commit-first template already: the approval (state, SOW_APPROVED audit, lease, journal)
    commits as ONE joined command; the pipeline is told AFTER, outside any lock, and `signal_sent_at` +
    `redeliver_pending` re-drive a crash in the gap (an approval never lost, never sent twice).

    The delivery bookkeeping (`claim_delivery`/`release_delivery`/`signal_sent_at`) is system state about the
    already-authorised approval, written after it by the same tenant principal, not a customer command."""
    import asyncio

    from sbam_api.core.ids import uuid7
    from sbam_api.core.logging import correlation_id_var
    from sbam_api.core.offload import session_scope
    from sbam_api.sow import approve

    if (user.username or "").startswith(approve.SERVICE_ACCOUNT_PREFIX):
        raise approve.ApiError(403, approve.ErrorCode.WRONG_PORTAL, "Approval needs a person",
                               "A SOW is approved by an FDE signed in interactively, never by a service account.")  # fmt: skip
    correlation_id = correlation_id_var.get() or str(uuid7())
    async with session_scope(sessions) as look:  # read-only, no lock: can the pipeline take it?
        replaces = await asyncio.to_thread(approve._would_be_scope_change, look, user, project_id, number)
    if replaces is not None:
        async with session_scope(sessions) as look:
            waiting = await asyncio.to_thread(approve._waiting_build, look, user, project_id)
        await approve._precheck(get_client, project_id, replaces, waiting)
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> Any:
        require_assigned_fde(session, user, project_id)
        with operation_correlation(operation):
            return approve._prepare(session, user, project_id, number, body.sha256, correlation_id)

    prepared = await asyncio.to_thread(
        run_joined, runtime, user, business,
        command="sow_approve", payload=[str(project_id), number, body.sha256],
        key=operation, role=SessionRole.FDE,
    )  # fmt: skip
    if prepared.signal:
        await approve.deliver_approval(
            sessions,
            get_client,
            ctx=user.context(project_id),
            version_id=prepared.version_id,
            sha256=prepared.sha256,
            actor_id=str(user.user_id),
            scope_change=prepared.scope_change,
            correlation_id=correlation_id,
            redelivery=prepared.redelivery,
            with_search_attributes=with_search_attributes,
        )
    return prepared.approval
