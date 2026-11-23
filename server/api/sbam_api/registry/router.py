"""Runtime registry API (TD §8.3, §8.15, E12.1): the active skill-runtime image and its packages.

GET /api/v1/admin/registry -> admin portal (sbam-admin / super-admin)
GET /api/v1/registry       -> FDE portal, read-only
Same handler; 404 until a registry has been synced.
"""

from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sbam_contracts.runtime_registry import RuntimeRegistry
from sqlalchemy.orm import Session

from sbam_api.core.auth import admin, fde
from sbam_api.core.conventions import not_found
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions
from sbam_api.registry.repository import active_registry

router = APIRouter(tags=["registry"])


def db(request: Request) -> Iterator[Session]:
    """The request's one session (#670): shared with the auth path, closed when the request ends."""
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]


def _active(session: Session) -> RuntimeRegistry:
    registry = active_registry(session)
    if registry is None:
        raise not_found()
    return registry


@router.get("/admin/registry", response_model=RuntimeRegistry, dependencies=[Depends(admin)])
def admin_registry(session: Db) -> RuntimeRegistry:
    return _active(session)


@router.get("/registry", response_model=RuntimeRegistry, dependencies=[Depends(fde)])
def fde_registry(session: Db) -> RuntimeRegistry:
    return _active(session)
