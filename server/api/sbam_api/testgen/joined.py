"""Test-case writers on the joined customer command (FDE role, tenant-context lease: the admission
creates no per-project lease). Not mounted by default: a route uses these only when
`app.state.joined_commands` is set (see `identity/joined_runtime.py`).

The service functions never commit, so they ARE the apply paths. The FDE's assignment and the
project's active state are re-verified here under FOR SHARE locks in the same transaction (the
route's `active_project` guard is not trusted); the Sub-Skill row is then locked FOR UPDATE by the
service, so two writers take turns and the loser's stale dataset sha256 is a precise 412.
`rubric_grading` is the app setting, read by the route and passed in (never read in the command)."""

import uuid
from collections.abc import Callable
from typing import Any

from sbam_contracts.testgen import CasePost, CasePut, TestCaseOut
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects.joined import require_fde_active
from sbam_api.testgen import service


def _run[T](
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    command: str,
    payload: Any,
    key: str | None,
    step: Callable[[Session], T],
) -> T:
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> T:
        require_fde_active(session, user, project_id)
        with operation_correlation(operation):
            return step(session)

    return run_joined(
        runtime,
        user,
        business,
        command=command,
        payload=payload,
        key=operation,
        role=SessionRole.FDE,
    )


def edit_case_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    sub_id: uuid.UUID,
    case_id: uuid.UUID,
    put: CasePut,
    if_match: str | None,
    rubric_grading: bool,
    key: str | None,
) -> tuple[TestCaseOut, str]:
    return _run(
        runtime,
        user,
        project_id,
        "test_case_edit",
        [
            str(project_id),
            str(workflow_id),
            str(sub_id),
            str(case_id),
            put.model_dump(mode="json", exclude_unset=True),
            if_match,
            rubric_grading,
        ],
        key,
        lambda s: service.edit_case(
            s, user, project_id, workflow_id, sub_id, case_id, put, if_match, rubric_grading
        ),
    )


def add_case_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    sub_id: uuid.UUID,
    post: CasePost,
    if_match: str | None,
    rubric_grading: bool,
    key: str | None,
) -> tuple[TestCaseOut, str]:
    return _run(
        runtime,
        user,
        project_id,
        "test_case_add",
        [
            str(project_id),
            str(workflow_id),
            str(sub_id),
            post.model_dump(mode="json"),
            if_match,
            rubric_grading,
        ],
        key,
        lambda s: service.add_case(
            s, user, project_id, workflow_id, sub_id, post, if_match, rubric_grading
        ),
    )


def delete_case_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    sub_id: uuid.UUID,
    case_id: uuid.UUID,
    if_match: str | None,
    key: str | None,
) -> str:
    return _run(
        runtime,
        user,
        project_id,
        "test_case_delete",
        [str(project_id), str(workflow_id), str(sub_id), str(case_id), if_match],
        key,
        lambda s: service.delete_case(s, user, project_id, workflow_id, sub_id, case_id, if_match),
    )
