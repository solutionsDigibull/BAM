"""Sub-Skill build endpoints (TD §8): POST W/sub-skills/{sub_id}/retry (E10.2).

202 `RetryAccepted` once the build was told to retry; 409 NOT_IN_REVIEW when the Sub-Skill is not
in NEEDS_FDE_REVIEW or a failed state; 404 for a project the FDE isn't assigned to or an unknown
Sub-Skill; 400 without a valid Idempotency-Key; 503 when Temporal is down. W is
`/projects/{project_id}/workflows/{workflow_id}`.
"""

import asyncio
from collections.abc import Iterator
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from sbam_contracts.build import RetryAccepted, RetryRequest, SubSkillRetry
from sbam_contracts.build_dashboard import BuildsResponse, GatesResponse
from sbam_contracts.build_timeline import BuildTimelineResponse
from sbam_contracts.code_view import (
    CodeAttemptList,
    CodeDiff,
    CodeFileView,
    WorkflowCodeTree,
    WorkflowFileView,
)
from sbam_contracts.held_patch import HeldPatchResponse, PatchDecided, PatchDecision
from sbam_contracts.workflow_repos import WorkflowRepositories
from sqlalchemy.orm import Session

from sbam_api.builds import (
    code_view,
    dashboard,
    patch_decision,
    timeline,
    workflow_code,
    workflow_repos,
)
from sbam_api.builds.service import ensure_waiting, retry_build
from sbam_api.core.auth import CurrentUser, fde
from sbam_api.core.conventions import validate_idempotency_key
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions
from sbam_api.projects.guard import active_project
from sbam_api.storage.router import backend
from sbam_api.temporal.deps import temporal_client

router = APIRouter(tags=["builds"])

Project = Annotated[UUID, Depends(active_project)]  # assigned FDE; archived: writes 409
User = Annotated[CurrentUser, Depends(fde)]


def db(request: Request) -> Iterator[Session]:
    """The request's one session (#670): shared with the auth path, closed when the request ends."""
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]
BuildNo = Annotated[int | None, Query(ge=1)]
Cycle = Annotated[int | None, Query(ge=0)]
CodePath = Annotated[str, Query(min_length=1, max_length=256)]
Attempt = Annotated[int, Path(ge=0, le=2)]
CODE = "/projects/{project_id}/workflows/{workflow_id}/sub-skills/{sub_id}/code"
GateAttempt = Annotated[int | None, Query(ge=0, le=2)]


@router.get("/projects/{project_id}/workflows/{workflow_id}/builds")
def builds(project_id: Project, workflow_id: UUID, user: User, session: Db) -> BuildsResponse:
    return dashboard.builds(session, user, project_id, workflow_id)


@router.get("/projects/{project_id}/workflows/{workflow_id}/timeline")
def build_timeline(
    project_id: Project, workflow_id: UUID, user: User, session: Db
) -> BuildTimelineResponse:
    """#926: every Sub-Skill's newest build as ordered steps: transitions, model calls (tokens and
    cost), code attempts and failing gates, with the failure reason of a parked build."""
    return timeline.timeline(session, user, project_id, workflow_id)


@router.get("/projects/{project_id}/workflows/{workflow_id}/sub-skills/{sub_id}/gates")
def gates(
    project_id: Project,
    workflow_id: UUID,
    sub_id: UUID,
    user: User,
    session: Db,
    attempt: GateAttempt = None,
) -> GatesResponse:
    return dashboard.gates(session, user, project_id, workflow_id, sub_id, attempt)


@router.get("/projects/{project_id}/workflows/{workflow_id}/code")
def workflow_code_tree(
    project_id: Project, workflow_id: UUID, user: User, session: Db
) -> WorkflowCodeTree:
    """The whole Workflow's code as stored, a tag per file (read only, WG-15)."""
    return workflow_code.tree(session, user, project_id, workflow_id)


@router.get("/projects/{project_id}/workflows/{workflow_id}/code/files")
def workflow_code_file(
    project_id: Project,
    workflow_id: UUID,
    group: Annotated[str, Query(min_length=1, max_length=64)],
    path: CodePath,
    request: Request,
    user: User,
    session: Db,
) -> WorkflowFileView:
    """One file of the Workflow's code: `group` is a Sub-Skill id or `workflow` (read only)."""
    return workflow_code.file_view(
        session, backend(request), user, project_id, workflow_id, group, path
    )


@router.get("/projects/{project_id}/workflows/{workflow_id}/repositories")
def workflow_repositories(
    project_id: Project, workflow_id: UUID, request: Request, user: User, session: Db
) -> WorkflowRepositories:
    """The repositories the Workflow starts from: patches, scan report, components (read only)."""
    return workflow_repos.repositories(session, backend(request), user, project_id, workflow_id)


@router.get(f"{CODE}/attempts")
def code_attempts(
    project_id: Project,
    workflow_id: UUID,
    sub_id: UUID,
    user: User,
    session: Db,
    build_no: BuildNo = None,
    cycle: Cycle = None,
) -> CodeAttemptList:
    return code_view.attempts(session, user, project_id, workflow_id, sub_id, build_no, cycle)


@router.get(f"{CODE}/attempts/{{n}}/files")
def code_file(
    project_id: Project,
    workflow_id: UUID,
    sub_id: UUID,
    n: Attempt,
    path: CodePath,
    request: Request,
    user: User,
    session: Db,
    build_no: BuildNo = None,
    cycle: Cycle = None,
) -> CodeFileView:
    return code_view.file_view(
        session,
        backend(request),
        user,
        project_id,
        workflow_id,
        sub_id,
        n,
        path,
        build_no,
        cycle,
    )


@router.get(f"{CODE}/attempts/{{n}}/diff/{{m}}")
def code_diff(
    project_id: Project,
    workflow_id: UUID,
    sub_id: UUID,
    n: Attempt,
    m: Attempt,
    path: CodePath,
    request: Request,
    user: User,
    session: Db,
    build_no: BuildNo = None,
    cycle: Cycle = None,
) -> CodeDiff:
    return code_view.diff(
        session,
        backend(request),
        user,
        project_id,
        workflow_id,
        sub_id,
        n,
        m,
        path,
        build_no,
        cycle,
    )


@router.post(
    "/projects/{project_id}/workflows/{workflow_id}/sub-skills/{sub_id}/retry",
    status_code=202,
    response_model=RetryAccepted,
)
async def retry(
    project_id: Project,
    workflow_id: UUID,
    sub_id: UUID,
    body: RetryRequest,
    request: Request,
    user: User,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> RetryAccepted:
    key = validate_idempotency_key(idempotency_key)
    client = await temporal_client(request)
    return await retry_build(
        client,
        tenant_id=user.context(project_id).tenant_id,
        project_id=project_id,
        workflow_id=workflow_id,
        sub_skill_id=sub_id,
        retry=SubSkillRetry(reason=body.reason, idempotency_key=key, actor_id=str(user.user_id)),
    )


HELD = "/projects/{project_id}/workflows/{workflow_id}/sub-skills/{sub_id}/held-patch"
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header(alias="Idempotency-Key")]


@router.get(HELD)
def held_patch(
    project_id: Project, workflow_id: UUID, sub_id: UUID, user: User, session: Db
) -> HeldPatchResponse:
    held = patch_decision.get_held(session, user.context(project_id), workflow_id, sub_id)
    return HeldPatchResponse(held=held)


async def _decide(
    request: Request,
    user: CurrentUser,
    project_id: UUID,
    workflow_id: UUID,
    sub_id: UUID,
    key: str,
    body: PatchDecision,
    decision: Literal["ACCEPTED", "REJECTED"],
    if_match: str | None,
) -> PatchDecided:
    """Apply the decision, then send the existing `retry` (the same key: a repeat is one signal).
    The decision is committed before the signal, so if the signal fails the FDE can press retry and
    still start from the decided ISATVON."""
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.builds import joined  # lazy: import cycle

        return await joined.decide_via_runtime(
            runtime, app_sessions(request.app.state), lambda: temporal_client(request), user,
            project_id, workflow_id, sub_id, key, body, decision, if_match,
        )  # fmt: skip
    client = await temporal_client(request)
    tenant_id = user.context(project_id).tenant_id
    sessions = app_sessions(request.app.state)

    def seen_before() -> bool:
        with request_scoped(sessions) as session:  # the request's session; ends before the signal
            return patch_decision.decided(session, user, project_id, workflow_id, sub_id, key)

    def apply() -> None:
        with request_scoped(sessions) as session:
            if decision == "ACCEPTED":
                patch_decision.accept(
                    session, user, project_id, workflow_id, sub_id, if_match, key, body.reason
                )
            else:
                patch_decision.reject(
                    session, user, project_id, workflow_id, sub_id, key, body.reason
                )
            session.commit()

    # The database work runs in a worker thread (it blocks on connect and row locks); the request
    # holder and its session reach it through the copied context, one step at a time.
    if not await asyncio.to_thread(seen_before):
        await ensure_waiting(
            client,
            tenant_id=tenant_id,
            project_id=project_id,
            workflow_id=workflow_id,
            sub_skill_id=sub_id,
        )
        await asyncio.to_thread(apply)
    accepted = await retry_build(
        client,
        tenant_id=tenant_id,
        project_id=project_id,
        workflow_id=workflow_id,
        sub_skill_id=sub_id,
        retry=SubSkillRetry(
            reason=body.reason or f"ISATVON patch {decision.lower()}",
            idempotency_key=key,
            actor_id=str(user.user_id),
        ),
    )
    return PatchDecided(sub_skill_id=sub_id, build_no=accepted.build_no, decision=decision)


@router.post(HELD + "/accept", status_code=202)
async def accept_held_patch(
    project_id: Project,
    workflow_id: UUID,
    sub_id: UUID,
    request: Request,
    user: User,
    if_match: IfMatch = None,
    idempotency_key: IdemKey = None,
    body: PatchDecision | None = None,
) -> PatchDecided:
    key = validate_idempotency_key(idempotency_key)
    return await _decide(
        request,
        user,
        project_id,
        workflow_id,
        sub_id,
        key,
        body or PatchDecision(),
        "ACCEPTED",
        if_match,
    )


@router.post(HELD + "/reject", status_code=202)
async def reject_held_patch(
    project_id: Project,
    workflow_id: UUID,
    sub_id: UUID,
    request: Request,
    user: User,
    idempotency_key: IdemKey = None,
    body: PatchDecision | None = None,
) -> PatchDecided:
    key = validate_idempotency_key(idempotency_key)
    return await _decide(
        request,
        user,
        project_id,
        workflow_id,
        sub_id,
        key,
        body or PatchDecision(),
        "REJECTED",
        None,
    )
