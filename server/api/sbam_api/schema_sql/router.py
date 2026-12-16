"""Workflow schema.sql endpoints (E9.4, TD §8.8).

* `GET W/schema-sql?version=`: the newest version (or `version`) of the Workflow's schema.sql with
  its SCHEMA_SQL verdict and findings (`WorkflowSchemaSql`); 404 before any. FDE portal.
* `PUT W/schema-sql/source` (`SchemaSqlSourcePut`): a parsed, clean `.sql` document of the project
  becomes the base the next build uses; 422 SCHEMA_PARSE_ERROR (with the statement) for SQL the
  allowlist refuses, 409 WORKFLOW_BUILDING, 423 WORKFLOW_FROZEN. FDE portal.

Another tenant's or an unassigned project, a Workflow or document of another project: 404.
See `schema_sql/service.py`.
"""

from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from sbam_contracts.schema_sql import SchemaSqlSourcePut, WorkflowSchemaSql
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, fde
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions
from sbam_api.projects.guard import active_project
from sbam_api.schema_sql import service
from sbam_api.storage.base import StorageBackend
from sbam_api.storage.router import backend

router = APIRouter(tags=["schema-sql"])

W = "/projects/{project_id}/workflows/{workflow_id}"
Project = Annotated[UUID, Depends(active_project)]  # assigned FDE; archived: writes 409


def db(request: Request) -> Iterator[Session]:
    """The request's one session (#670): shared with the auth path, closed when the request ends."""
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]
Storage = Annotated[StorageBackend, Depends(backend)]


@router.get(W + "/schema-sql")
def get_schema_sql(
    project_id: Project,
    workflow_id: UUID,
    user: Annotated[CurrentUser, Depends(fde)],
    session: Db,
    storage: Storage,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> WorkflowSchemaSql:
    return service.get_schema(session, storage, user.context(project_id), workflow_id, version)


@router.put(W + "/schema-sql/source")
def set_schema_sql_source(
    project_id: Project,
    workflow_id: UUID,
    body: SchemaSqlSourcePut,
    user: Annotated[CurrentUser, Depends(fde)],
    session: Db,
    storage: Storage,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> WorkflowSchemaSql:
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.schema_sql import joined  # lazy: import cycle

        return joined.set_source_via_runtime(
            runtime, storage, user, project_id, workflow_id, body, idempotency_key
        )
    out = service.set_source(session, storage, user, project_id, workflow_id, body)
    session.commit()
    return out
