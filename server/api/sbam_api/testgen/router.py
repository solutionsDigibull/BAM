"""Test data endpoints (E13.4, TD §8.8). FDE portal; see `testgen/service.py` for the rules.

* `GET W/sub-skills/{sub_id}/tests`: the newest dataset with its cases (`TestsResponse`); `ETag` is
  the dataset's `sha256`. No dataset yet: `{"dataset": null}`.
* `PUT W/sub-skills/{sub_id}/tests/cases/{case_id}` (`CasePut`, `If-Match`): change a case.
* `POST W/sub-skills/{sub_id}/tests/cases` (`CasePost`, `If-Match`): add a case (kind `FDE`), 201.
* `DELETE W/sub-skills/{sub_id}/tests/cases/{case_id}` (`If-Match`): 204; 409 `MIN_TEST_CASES` when
  fewer than three cases would remain.

Every write makes a new dataset version and answers its `sha256` as the new `ETag`. 422 names the
field (`/input/amount`); 423 a certified or frozen Sub-Skill; 428 / 412 for `If-Match`; 404 another
tenant's, an unassigned project's or another Workflow's Sub-Skill.
"""

from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from sbam_contracts.testgen import CasePost, CasePut, TestCaseOut, TestsResponse
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, fde
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions
from sbam_api.projects.guard import active_project
from sbam_api.testgen import service

router = APIRouter(tags=["testgen"])

W = "/projects/{project_id}/workflows/{workflow_id}"
S = W + "/sub-skills/{sub_id}/tests"
Project = Annotated[UUID, Depends(active_project)]  # assigned FDE; archived: writes 409
User = Annotated[CurrentUser, Depends(fde)]


def db(request: Request) -> Iterator[Session]:
    """The request's one session (#670): shared with the auth path, closed when the request ends."""
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]


def _rubric_grading(request: Request) -> bool:
    return bool(request.app.state.settings.rubric_grading)


RubricGrading = Annotated[bool, Depends(_rubric_grading)]
IfMatch = Annotated[str | None, Header()]
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]


def _etag(sha: str) -> str:
    return f'"{sha}"'


@router.get(S)
def get_tests(
    project_id: Project,
    workflow_id: UUID,
    sub_id: UUID,
    user: User,
    session: Db,
    response: Response,
) -> TestsResponse:
    tests = service.get_tests(session, user.context(project_id), workflow_id, sub_id)
    if tests.dataset is not None:
        response.headers["ETag"] = _etag(tests.dataset.sha256)
    return tests


@router.put(S + "/cases/{case_id}")
def put_case(
    project_id: Project,
    workflow_id: UUID,
    sub_id: UUID,
    case_id: UUID,
    body: CasePut,
    user: User,
    session: Db,
    response: Response,
    rubric_grading: RubricGrading,
    request: Request,
    if_match: IfMatch = None,
    idempotency_key: IdempotencyKey = None,
) -> TestCaseOut:
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        case, sha = service.edit_case(
            session, user, project_id, workflow_id, sub_id, case_id, body, if_match, rubric_grading
        )
        session.commit()
    else:
        from sbam_api.testgen import joined  # lazy: import cycle

        case, sha = joined.edit_case_via_runtime(
            runtime,
            user,
            project_id,
            workflow_id,
            sub_id,
            case_id,
            body,
            if_match,
            rubric_grading,
            idempotency_key,
        )
    response.headers["ETag"] = _etag(sha)
    return case


@router.post(S + "/cases", status_code=201)
def post_case(
    project_id: Project,
    workflow_id: UUID,
    sub_id: UUID,
    body: CasePost,
    user: User,
    session: Db,
    response: Response,
    rubric_grading: RubricGrading,
    request: Request,
    if_match: IfMatch = None,
    idempotency_key: IdempotencyKey = None,
) -> TestCaseOut:
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        case, sha = service.add_case(
            session, user, project_id, workflow_id, sub_id, body, if_match, rubric_grading
        )
        session.commit()
    else:
        from sbam_api.testgen import joined  # lazy: import cycle

        case, sha = joined.add_case_via_runtime(
            runtime,
            user,
            project_id,
            workflow_id,
            sub_id,
            body,
            if_match,
            rubric_grading,
            idempotency_key,
        )
    response.headers["ETag"] = _etag(sha)
    return case


@router.delete(S + "/cases/{case_id}", status_code=204)
def delete_case(
    project_id: Project,
    workflow_id: UUID,
    sub_id: UUID,
    case_id: UUID,
    user: User,
    session: Db,
    request: Request,
    if_match: IfMatch = None,
    idempotency_key: IdempotencyKey = None,
) -> Response:
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        sha = service.delete_case(session, user, project_id, workflow_id, sub_id, case_id, if_match)
        session.commit()
    else:
        from sbam_api.testgen import joined  # lazy: import cycle

        sha = joined.delete_case_via_runtime(
            runtime, user, project_id, workflow_id, sub_id, case_id, if_match, idempotency_key
        )
    return Response(status_code=204, headers={"ETag": _etag(sha)})
