"""Project workspace pipeline endpoints (TD §8.4, E4.1; start from E10.1):

* `POST P/pipeline/start`: 202 `{"run": Run}`. 404 unassigned or other tenant; 409 PROJECT_ARCHIVED,
  PIPELINE_RUNNING, NO_DOCUMENTS or INVALID_TRANSITION; 503 TEMPORAL_UNAVAILABLE (state unchanged).
  The documents come from the database, not the request. A repeated `Idempotency-Key` (<= 128
  characters) answers the same run.
* `GET P/pipeline`: the dashboard's state, step timeline and document counts.
"""

from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from sbam_contracts.projects import PipelineTimeline
from sbam_contracts.runs import RunAccepted
from sbam_contracts.state_machines import ProjectPipelineState
from sqlalchemy.orm import Session

from sbam_api.audit.repository import entity_history
from sbam_api.core.auth import CurrentUser, fde
from sbam_api.core.conventions import not_found
from sbam_api.core.request_session import request_scoped
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.settings import Settings
from sbam_api.db.session import app_sessions
from sbam_api.ingest.repository import DocumentVersionRepository
from sbam_api.pipeline.service import MAX_IDEMPOTENCY_KEY, start_project_pipeline
from sbam_api.pipeline.timeline import build_counts, build_steps
from sbam_api.projects.guard import active_project
from sbam_api.projects.repository import ProjectRepository
from sbam_api.temporal.deps import temporal_client

router = APIRouter(tags=["pipeline"])

Project = Annotated[UUID, Depends(active_project)]  # assigned FDE; archived: writes 409
User = Annotated[CurrentUser, Depends(fde)]


def db(request: Request) -> Iterator[Session]:
    """The request's one session (#670): shared with the auth path, closed when the request ends."""
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]
IdempotencyKey = Annotated[str | None, Header(min_length=1, max_length=MAX_IDEMPOTENCY_KEY)]


@router.post("/projects/{project_id}/pipeline/start", status_code=202, response_model=RunAccepted)
async def start(
    project_id: Project,
    request: Request,
    user: User,
    idempotency_key: IdempotencyKey = None,
) -> RunAccepted:
    settings: Settings = request.app.state.settings
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.pipeline import joined  # lazy: import cycle

        run = await joined.start_via_runtime(
            runtime,
            app_sessions(request.app.state),
            lambda: temporal_client(request),
            user,
            project_id,
            idempotency_key=idempotency_key,
            with_search_attributes=settings.temporal_search_attributes,
        )
        return RunAccepted(run=run)
    run = await start_project_pipeline(
        app_sessions(request.app.state),
        lambda: temporal_client(request),
        user,
        project_id,
        idempotency_key=idempotency_key,
        with_search_attributes=settings.temporal_search_attributes,
    )
    return RunAccepted(run=run)


@router.get("/projects/{project_id}/pipeline")
def pipeline(project_id: Project, user: User, session: Db) -> PipelineTimeline:
    ctx = user.context(project_id)
    project = ProjectRepository(session, ctx).get(project_id)
    if project is None:
        raise not_found()
    state = ProjectPipelineState(project.state)
    history = entity_history(session, ctx.tenant_id, "project_pipeline", str(project_id))
    counts = DocumentVersionRepository(session, ctx).count_by_state()
    return PipelineTimeline(
        state=state, steps=build_steps(state, history), counts=build_counts(counts)
    )
