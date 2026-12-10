# ruff: noqa: E501
"""Workbench breakdown edits on the joined command (FDE role, tenant-context lease).

Editing a Sub-Skill / Macro Skill and deleting a Sub-Skill write business rows, the edit log and the
audit trail, so they are commands: a revoked session can no longer edit. The assignment and the active
project are re-verified IN the transaction (member FOR SHARE, then project FOR SHARE). The edit
functions are already `apply_*`-shaped (they do not commit); the joined command owns the one commit.
The result is returned as plain values so the route sets its ETag header. Not mounted by default
(`app.state.joined_commands`)."""

import uuid
from typing import Any

from sbam_contracts.isatvon_macros import MacroSkillOut
from sbam_contracts.isatvon_workbench import SubSkillPatch, WorkbenchSubSkill
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.isatvon import edits
from sbam_api.isatvon.tree import workbench_row
from sbam_api.projects.joined import require_fde_active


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
        require_fde_active(session, user, project_id)
        with operation_correlation(operation), edits.conflicts_are_409():
            return work(session)

    return run_joined(
        runtime,
        user,
        business,
        command=command,
        payload=payload,
        key=operation,
        role=SessionRole.FDE,
    )


def edit_sub_skill_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    sub_id: uuid.UUID,
    body: SubSkillPatch,
    if_match: str | None,
    key: str | None,
) -> tuple[WorkbenchSubSkill, str]:
    def work(session: Session) -> tuple[WorkbenchSubSkill, str]:
        sub = edits.edit_sub_skill(session, user, project_id, workflow_id, sub_id, body, if_match)
        return workbench_row(sub), sub.content_sha256

    return _run(
        runtime, user, project_id, "isatvon_sub_skill_edit",
        [str(project_id), str(workflow_id), str(sub_id), body.model_dump(mode="json"), if_match],
        key, work,
    )  # fmt: skip


def delete_sub_skill_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    sub_id: uuid.UUID,
    if_match: str | None,
    key: str | None,
) -> None:
    def work(session: Session) -> None:
        edits.delete_sub_skill(session, user, project_id, workflow_id, sub_id, if_match)

    _run(
        runtime, user, project_id, "isatvon_sub_skill_delete",
        [str(project_id), str(workflow_id), str(sub_id), if_match],
        key, work,
    )  # fmt: skip


def edit_macro_skill_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    macro_id: uuid.UUID,
    body: Any,
    if_match: str | None,
    key: str | None,
) -> tuple[MacroSkillOut, int]:
    def work(session: Session) -> tuple[MacroSkillOut, int]:
        macro = edits.edit_macro_skill(session, user, project_id, workflow_id, macro_id, body, if_match)
        return MacroSkillOut.model_validate(macro, from_attributes=True), macro.row_version

    return _run(
        runtime, user, project_id, "isatvon_macro_skill_edit",
        [str(project_id), str(workflow_id), str(macro_id), body.model_dump(mode="json"), if_match],
        key, work,
    )  # fmt: skip
