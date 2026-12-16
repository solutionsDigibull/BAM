"""Knowledge endpoints (TD §8, E5.2).

* `POST P/knowledge/rebuild`: 202 `{"run": Run}`; the new knowledge version is BUILDING. 404
  unassigned or other tenant; 409 KNOWLEDGE_BUILDING while a version is being built (or the
  pipeline is about to build one), PROJECT_ARCHIVED; 503 TEMPORAL_UNAVAILABLE. A repeated
  `Idempotency-Key` answers the same run.
* `POST P/knowledge/{kv_id}/cancel`: 202 `KnowledgeVersionOut`; asks the BUILDING version's build
  to stop (it ends FAILED `KnowledgeBuildCancelled`). 404 unassigned, other tenant or unknown;
  409 INVALID_TRANSITION when it is not BUILDING. A repeat, or a repeated `Idempotency-Key`, is a
  no-op (#1199).
* `GET P/knowledge`: the project's versions, newest first (E5.4).
* `GET P/knowledge/{kv_id}/graph?cursor&limit&type&q`: a page of the version's graph, from its OKF
  bundle. 409 KNOWLEDGE_NOT_READY while BUILDING / FAILED; OUTDATED stays readable. 400
  INVALID_CURSOR for a cursor of another version or filter, or edited.
* `GET P/knowledge/{kv_id}/nodes/{node_id}`: the node, its neighbours (<= 100) and its source
  passages (<= 4000 characters each; the full text is in the bundle).
* `POST P/knowledge/{kv_id}/verify`: 202 `{"run": Run}`; an LLM writes question/answer pairs from
  the version's graph in the worker (#1487). 409 KNOWLEDGE_NOT_READY, 404, 503 as above.
* `GET P/knowledge/{kv_id}/verify`: the version's stored pairs (`verification` None until asked).
* `GET P/knowledge/{kv_id}/okf-bundle`: 302 to a signed URL (300 s) of the bundle's six parts as a
  zip. Read-only: no route changes a node or an edge. 20 requests/s per user, then 429.
"""

import asyncio
from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.responses import RedirectResponse
from sbam_contracts.api import ErrorCode
from sbam_contracts.knowledge import (
    MAX_GRAPH_LIMIT,
    KnowledgeDiff,
    KnowledgeGraphPage,
    KnowledgeNodeDetail,
    KnowledgeVerifyOut,
    KnowledgeVersionList,
    KnowledgeVersionOut,
)
from sbam_contracts.runs import RunAccepted
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, fde
from sbam_api.core.conventions import ApiError, not_found
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.request_session import request_scoped
from sbam_api.core.settings import Settings
from sbam_api.db.session import app_sessions
from sbam_api.knowledge import graph, verify
from sbam_api.knowledge.repository import KnowledgeVersionRepository
from sbam_api.knowledge.service import request_cancel, start_rebuild
from sbam_api.pipeline.service import MAX_IDEMPOTENCY_KEY
from sbam_api.projects.guard import active_project
from sbam_api.storage.router import backend
from sbam_api.storage.signing import link_holder, signed_url
from sbam_api.temporal.deps import temporal_client

router = APIRouter(tags=["knowledge"])

Project = Annotated[UUID, Depends(active_project)]  # assigned FDE; archived: writes 409
User = Annotated[CurrentUser, Depends(fde)]


def db(request: Request) -> Iterator[Session]:
    """The request's one session (#670): shared with the auth path, closed when the request ends."""
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]
IdempotencyKey = Annotated[str | None, Header(min_length=1, max_length=MAX_IDEMPOTENCY_KEY)]


@router.post(
    "/projects/{project_id}/knowledge/rebuild", status_code=202, response_model=RunAccepted
)
async def rebuild(
    project_id: Project,
    request: Request,
    user: User,
    idempotency_key: IdempotencyKey = None,
) -> RunAccepted:
    settings: Settings = request.app.state.settings
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.knowledge import joined  # lazy: import cycle

        run = await joined.rebuild_via_runtime(
            runtime,
            app_sessions(request.app.state),
            lambda: temporal_client(request),
            user,
            project_id,
            idempotency_key=idempotency_key,
            with_search_attributes=settings.temporal_search_attributes,
        )
        return RunAccepted(run=run)
    run = await start_rebuild(
        app_sessions(request.app.state),
        lambda: temporal_client(request),
        user,
        project_id,
        idempotency_key=idempotency_key,
        with_search_attributes=settings.temporal_search_attributes,
    )
    return RunAccepted(run=run)


@router.post(
    "/projects/{project_id}/knowledge/{kv_id}/cancel",
    status_code=202,
    response_model=KnowledgeVersionOut,
)
def cancel(
    project_id: Project,
    kv_id: UUID,
    user: User,
    session: Db,
    request: Request,
    idempotency_key: IdempotencyKey = None,
) -> KnowledgeVersionOut:
    """#1199: ask the running build to stop. No If-Match: the version has no row_version on the
    wire, and the write is idempotent (set once, a repeat changes nothing)."""
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.knowledge import joined  # lazy: import cycle

        return joined.cancel_via_runtime(runtime, user, project_id, kv_id, idempotency_key)
    return request_cancel(session, user, project_id, kv_id, idempotency_key=idempotency_key)


OKF_URL_TTL = 300
NodeId = Annotated[str, Path(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9:_-]+$")]


def limited(user: User) -> CurrentUser:
    graph.limiter.check(str(user.user_id))
    return user


Reader = Annotated[CurrentUser, Depends(limited)]


def _secret(request: Request) -> str | None:
    settings: Settings = request.app.state.settings
    key = settings.storage_signing_key
    return key.get_secret_value() if key else None


def _cursor_secret(request: Request) -> bytes:
    return (_secret(request) or "sbam-knowledge-cursor").encode()


@router.get("/projects/{project_id}/knowledge")
def versions(project_id: Project, user: Reader, session: Db) -> KnowledgeVersionList:
    return graph.list_versions(session, user.context(project_id))


@router.get("/projects/{project_id}/knowledge/{kv_id}/graph")
def graph_page(
    project_id: Project,
    kv_id: UUID,
    request: Request,
    user: Reader,
    session: Db,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_GRAPH_LIMIT)] = 100,
    type: Annotated[str | None, Query(max_length=1000)] = None,  # the API's name for it
    q: Annotated[str | None, Query(max_length=1000)] = None,
) -> KnowledgeGraphPage:
    types, query = graph.clean_types(type), graph.clean_query(q)
    row = graph.readable_version(session, user.context(project_id), kv_id)
    loaded = graph.load(backend(request), row)
    return graph.graph_page(
        loaded,
        row,
        secret=_cursor_secret(request),
        cursor=cursor,
        limit=limit,
        types=types,
        q=query,
    )


@router.get("/projects/{project_id}/knowledge/{kv_id}/diff")
def diff(
    project_id: Project,
    kv_id: UUID,
    request: Request,
    user: Reader,
    session: Db,
    against: Annotated[UUID | None, Query()] = None,
) -> KnowledgeDiff:
    """What this version gained and lost against an older one (default: the one before it)."""
    ctx = user.context(project_id)
    row = graph.readable_version(session, ctx, kv_id)
    if against is None:
        older = KnowledgeVersionRepository(session, ctx).latest_before(row.version)
        while older is not None and (older.state not in graph.READABLE or not older.okf_bundle_key):
            older = KnowledgeVersionRepository(session, ctx).latest_before(older.version)
        if older is None:
            raise not_found()  # the first version has nothing to compare with
    else:
        older = graph.readable_version(session, ctx, against)
    if older.id == row.id:
        raise ApiError(400, ErrorCode.VALIDATION_ERROR, "Same version", "Pick another version.")
    return graph.diff(session, ctx, backend(request), row, older)


@router.get("/projects/{project_id}/knowledge/{kv_id}/nodes/{node_id}")
def node(
    project_id: Project,
    kv_id: UUID,
    node_id: NodeId,
    request: Request,
    user: Reader,
    session: Db,
) -> KnowledgeNodeDetail:
    ctx = user.context(project_id)
    row = graph.readable_version(session, ctx, kv_id)
    loaded = graph.load(backend(request), row)
    return graph.node_detail(session, ctx, loaded, row, node_id)


@router.get(
    "/projects/{project_id}/knowledge/{kv_id}/okf-bundle",
    status_code=302,
    response_class=RedirectResponse,
)
def okf_bundle(
    project_id: Project, kv_id: UUID, request: Request, user: Reader, session: Db
) -> RedirectResponse:
    ctx = user.context(project_id)
    row = graph.readable_version(session, ctx, kv_id)
    storage = backend(request)
    key = graph.store_zip(storage, ctx, graph.bundle_zip(storage, graph.load(storage, row)))
    url = signed_url(
        _secret(request),
        key,
        ctx,
        OKF_URL_TTL,
        holder=link_holder(user.user_id, user.session_id),
        filename=f"okf-bundle-v{row.version}-{project_id.hex[:8]}.zip",
        content_type="application/zip",
    )
    return RedirectResponse(url, status_code=302)


@router.post(
    "/projects/{project_id}/knowledge/{kv_id}/verify", status_code=202, response_model=RunAccepted
)
async def start_verify(
    project_id: Project, kv_id: UUID, request: Request, user: User
) -> RunAccepted:
    """#1487: ask the worker for Verify question/answer pairs from this version's graph."""
    sessions = app_sessions(request.app.state)
    await asyncio.to_thread(verify.check_readable, sessions, user, project_id, kv_id)
    settings: Settings = request.app.state.settings
    run = await verify.start_verify(
        sessions,
        lambda: temporal_client(request),
        user,
        project_id,
        kv_id,
        with_search_attributes=settings.temporal_search_attributes,
    )
    return RunAccepted(run=run)


@router.get("/projects/{project_id}/knowledge/{kv_id}/verify")
def verify_pairs(project_id: Project, kv_id: UUID, user: Reader, session: Db) -> KnowledgeVerifyOut:
    return verify.get_verify(session, user.context(project_id), kv_id)
