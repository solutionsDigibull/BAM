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
