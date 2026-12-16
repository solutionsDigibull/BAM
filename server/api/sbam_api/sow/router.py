"""SOW endpoints (TD §8.7, E6.3). FDE of the project only; another tenant or project is 404.

* `GET P/sow`: the SOW, its current and approved versions, and the ETag a save sends.
* `GET P/sow/versions`: every version, newest first.
* `GET P/sow/versions/{v}`: TipTap + structured + citations; `ETag` header.
* `POST P/sow/versions {content_tiptap, base_version}` + `If-Match`: 201 a new version (EDITED,
  IN_REVIEW) with the new `ETag`; 200 the current version when the content is the same. 428 without
  If-Match, 409 SOW_VERSION_CONFLICT for a stale ETag or base, 422 template / schema / citation,
  423 SOW_LOCKED when approved, 413 over 2 MB.
* `GET P/sow/versions/{v}/diff/{other}`: section by section, what changed from v to other.
* `POST P/sow/new-version {reason}`: 201 the scope-change draft (copy of the approved version,
  IN_REVIEW) with the new `ETag`; 409 NO_APPROVED_SOW / DRAFT_EXISTS; see `new_version.py` (E7.2).
* `POST P/sow/revert {reason?}`: 200 the approved version, the open draft dropped (SUPERSEDED)
  and the project back at its Workflow, with the new `ETag`; 409 NO_APPROVED_SOW /
  NOT_IN_REVIEW / SOW_GENERATING; see `revert.py`.
* `GET P/sow/versions/{v}/impact`: which Macro / Sub-Skills approving draft v invalidates; 409
  NO_APPROVED_SOW, or NOT_IN_REVIEW when v is not a draft derived from the approved version.
* `POST P/sow/regenerate {hint?}` + `Idempotency-Key`: 202 `{"run": Run}`; see `regenerate.py`.
* `POST P/sow/versions/{v}/approve {sha256}`: the hash-bound approval (`approve.py`, E7.1).
* `GET P/sow/versions/{v}/citations/{okf_ref_id}` (+ `/source`): the citation panel
  (`citations.py`).
* `GET P/sow/clarifications`: the pre-SOW questions, 200 or 503 CLARIFY_TIMEOUT; see `clarify.py`.
* `GET P/sow/versions/{v}/export?format=pdf|docx|md`: 302 to a signed URL (300 s); see `exports.py`.
"""

from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from fastapi.responses import RedirectResponse
from sbam_contracts.runs import RunAccepted
from sbam_contracts.sow_api import (
    ExportFormat,
    SowApproval,
    SowApproveRequest,
    SowCitationDetail,
    SowDiff,
    SowImpact,
    SowNewVersionRequest,
    SowOverview,
    SowRegenerateRequest,
    SowRevertRequest,
    SowSaveRequest,
    SowVersionDetail,
    SowVersionList,
    SowVersionSummary,
)
from sbam_contracts.sow_clarify import ClarificationQuestions
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, fde
from sbam_api.core.conventions import content_disposition, validate_idempotency_key
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.logging import correlation_id_var
from sbam_api.core.request_session import request_scoped
from sbam_api.core.settings import Settings
from sbam_api.db.session import app_sessions
from sbam_api.pipeline.service import MAX_IDEMPOTENCY_KEY
from sbam_api.projects.guard import active_project
from sbam_api.sow import citations, impact, versions
from sbam_api.sow.approve import approve_version
from sbam_api.sow.clarify import clarification_questions
from sbam_api.sow.exports import DOWNLOAD_CONTENT_TYPES, download_name, export_key
from sbam_api.sow.new_version import start_new_version
from sbam_api.sow.regenerate import start_regenerate
from sbam_api.sow.revert import revert_to_approved
from sbam_api.storage.router import backend
from sbam_api.storage.signing import link_holder, signed_url
from sbam_api.temporal.deps import temporal_client

router = APIRouter(tags=["sow"])

Project = Annotated[UUID, Depends(active_project)]  # assigned FDE; archived: writes 409
User = Annotated[CurrentUser, Depends(fde)]


def db(request: Request) -> Iterator[Session]:
    """The request's one session (#670): shared with the auth path, closed when the request ends."""
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]
Version = Annotated[int, Path(ge=1, le=100_000)]
IdempotencyKey = Annotated[str | None, Header(min_length=1, max_length=MAX_IDEMPOTENCY_KEY)]


@router.get("/projects/{project_id}/sow")
def sow(project_id: Project, user: User, session: Db) -> SowOverview:
    return versions.overview(session, user, project_id)


@router.get("/projects/{project_id}/sow/versions")
def sow_versions(project_id: Project, user: User, session: Db) -> SowVersionList:
    return versions.list_versions(session, user, project_id)


@router.get("/projects/{project_id}/sow/versions/{version}")
def sow_version(
    project_id: Project, version: Version, response: Response, user: User, session: Db
) -> SowVersionDetail:
    out, tag = versions.detail(session, user, project_id, version)
    response.headers["ETag"] = tag
    return out


@router.post("/projects/{project_id}/sow/versions", status_code=201)
def save_sow_version(
    project_id: Project,
    body: SowSaveRequest,
    request: Request,
    response: Response,
    user: User,
    session: Db,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> SowVersionSummary:
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        saved = versions.save(
            session,
            backend(request),
            user,
            project_id,
            body,
            if_match,
            correlation_id_var.get() or "sow-save",
        )
    else:
        from sbam_api.sow import joined  # lazy: import cycle

        saved = joined.save_version_via_runtime(
            runtime, backend(request), user, project_id, body, if_match, idempotency_key
        )
    response.headers["ETag"] = saved.etag
    if not saved.created:
        response.status_code = 200
    return saved.version


@router.post("/projects/{project_id}/sow/new-version", status_code=201)
def sow_new_version(
    project_id: Project,
    body: SowNewVersionRequest,
    request: Request,
    response: Response,
    user: User,
    session: Db,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> SowVersionSummary:
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        saved = start_new_version(
            session, user, project_id, body, correlation_id_var.get() or "sow-new-version"
        )
    else:
        from sbam_api.sow import joined  # lazy: import cycle

        saved = joined.new_version_via_runtime(runtime, user, project_id, body, idempotency_key)
    response.headers["ETag"] = saved.etag
    return saved.version


@router.post("/projects/{project_id}/sow/revert")
def sow_revert(
    project_id: Project,
    request: Request,
    response: Response,
    user: User,
    session: Db,
    body: SowRevertRequest | None = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> SowVersionSummary:
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        saved = revert_to_approved(
            session,
            user,
            project_id,
            body or SowRevertRequest(),
            correlation_id_var.get() or "sow-revert",
        )
    else:
        from sbam_api.sow import joined  # lazy: import cycle

        saved = joined.revert_via_runtime(
            runtime, user, project_id, body or SowRevertRequest(), idempotency_key
        )
    response.headers["ETag"] = saved.etag
    return saved.version


@router.get("/projects/{project_id}/sow/versions/{version}/impact")
def sow_impact(project_id: Project, version: Version, user: User, session: Db) -> SowImpact:
    return impact.preview(session, user, project_id, version)


@router.get("/projects/{project_id}/sow/versions/{version}/diff/{other}")
def sow_diff(
    project_id: Project,
    version: Version,
    other: Annotated[int, Path(ge=1, le=100_000)],
    user: User,
    session: Db,
) -> SowDiff:
    return versions.diff(session, user, project_id, version, other)


@router.post("/projects/{project_id}/sow/regenerate", status_code=202, response_model=RunAccepted)
async def regenerate_sow(
    project_id: Project,
    request: Request,
    user: User,
    body: SowRegenerateRequest | None = None,
    idempotency_key: IdempotencyKey = None,
) -> RunAccepted:
    if idempotency_key is not None:
        validate_idempotency_key(idempotency_key)
    settings: Settings = request.app.state.settings
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.sow import joined  # lazy: import cycle

        run = await joined.regenerate_via_runtime(
            runtime,
            app_sessions(request.app.state),
            lambda: temporal_client(request),
            user,
            project_id,
            body.hint if body else None,
            idempotency_key,
            answers=body.answers if body else None,
            with_search_attributes=settings.temporal_search_attributes,
        )
        return RunAccepted(run=run)
    run = await start_regenerate(
        app_sessions(request.app.state),
        lambda: temporal_client(request),
        user,
        project_id,
        body.hint if body else None,
        idempotency_key=idempotency_key,
        answers=body.answers if body else None,
        with_search_attributes=settings.temporal_search_attributes,
    )
    return RunAccepted(run=run)


@router.get("/projects/{project_id}/sow/clarifications")
async def sow_clarifications(
    project_id: Project, request: Request, user: User
) -> ClarificationQuestions:
    return await clarification_questions(
        app_sessions(request.app.state), lambda: temporal_client(request), user, project_id
    )


EXPORT_URL_TTL = 300


@router.get(
    "/projects/{project_id}/sow/versions/{version}/export",
    status_code=302,
    response_class=RedirectResponse,
)
async def export_sow_version(
    project_id: Project,
    version: Version,
    format: Annotated[ExportFormat, Query()],  # the API's name for it
    request: Request,
    user: User,
) -> RedirectResponse:
    key = await export_key(
        app_sessions(request.app.state),
        lambda: temporal_client(request),
        user,
        project_id,
        version,
        format,
    )
    settings: Settings = request.app.state.settings
    secret = settings.storage_signing_key
    url = signed_url(
        secret.get_secret_value() if secret else None,
        key,
        user.context(project_id),
        EXPORT_URL_TTL,
        holder=link_holder(user.user_id, user.session_id),
        filename=download_name(project_id, version, format),
        content_type=DOWNLOAD_CONTENT_TYPES[format],
    )
    return RedirectResponse(url, status_code=302)


OkfRefId = Annotated[str, Path(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9#:._-]+$")]


@router.get("/projects/{project_id}/sow/versions/{version}/citations/{okf_ref_id}")
def sow_citation(
    project_id: Project,
    version: Version,
    okf_ref_id: OkfRefId,
    request: Request,
    user: User,
    session: Db,
) -> SowCitationDetail:
    return citations.detail(session, backend(request), user, project_id, version, okf_ref_id)


@router.get(
    "/projects/{project_id}/sow/versions/{version}/citations/{okf_ref_id}/source",
    response_class=Response,
    responses={200: {"content": {"text/markdown": {}}}},
)
def sow_citation_source(
    project_id: Project,
    version: Version,
    okf_ref_id: OkfRefId,
    request: Request,
    user: User,
    session: Db,
) -> Response:
    found = citations.source(session, backend(request), user, project_id, version, okf_ref_id)
    return Response(
        found.text.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": content_disposition(found.filename),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/projects/{project_id}/sow/versions/{version}/approve")
async def approve_sow_version(
    project_id: Project,
    version: Version,
    body: SowApproveRequest,
    request: Request,
    user: User,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> SowApproval:
    settings: Settings = request.app.state.settings
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.sow import joined  # lazy: import cycle

        return await joined.approve_via_runtime(  # type: ignore[no-any-return]
            runtime,
            app_sessions(request.app.state),
            lambda: temporal_client(request),
            user,
            project_id,
            version,
            body,
            idempotency_key,
            with_search_attributes=settings.temporal_search_attributes,
        )
    return await approve_version(
        app_sessions(request.app.state),
        lambda: temporal_client(request),
        user,
        project_id,
        version,
        body,
        with_search_attributes=settings.temporal_search_attributes,
    )
