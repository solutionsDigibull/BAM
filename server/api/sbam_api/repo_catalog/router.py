"""`GET /projects/{project_id}/repo-catalog`: the repository candidates of a project, read-only.

The build reads this to offer repositories (ADR 0028). It is auto-discovered; it changes nothing
in the masters and nobody's right to edit them.
"""

from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sbam_contracts.repo_catalog import RepoCatalog
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, fde
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions
from sbam_api.projects.guard import active_project
from sbam_api.repo_catalog import service

router = APIRouter(tags=["repo-catalog"])

Project = Annotated[
    UUID, Depends(active_project)
]  # assigned FDE; another tenant or unassigned: 404
User = Annotated[CurrentUser, Depends(fde)]


def db(request: Request) -> Iterator[Session]:
    """The request's one session (#670): shared with the auth path, closed when the request ends."""
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]


@router.get("/projects/{project_id}/repo-catalog")
def repo_catalog(project_id: Project, user: User, session: Db) -> RepoCatalog:
    return service.build(session, user, project_id)
