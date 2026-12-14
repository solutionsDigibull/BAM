"""Admin License & Payments (#1246).

GET /api/v1/admin/licenses -> the tenant's rows (the wireframe's 5 until it saves its own), ETag
PUT /api/v1/admin/licenses -> replace every row; `If-Match` required; audited
"""

from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response
from sbam_contracts.admin_licenses import Licenses, LicensesView
from sqlalchemy.orm import Session

from sbam_api.admin_licenses import service
from sbam_api.core.auth import CurrentUser, admin
from sbam_api.core.conventions import etag
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions

router = APIRouter(tags=["admin-licenses"])

Admin = Annotated[CurrentUser, Depends(admin)]


def db(request: Request) -> Iterator[Session]:
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]


@router.get("/admin/licenses")
def get_licenses(user: Admin, session: Db, response: Response) -> LicensesView:
    view, version = service.get(session, user)
    response.headers["ETag"] = etag(version)
    return view


@router.put("/admin/licenses")
def put_licenses(
    body: Licenses,
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> LicensesView:
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        view, version = service.put(session, user, body, if_match)
    else:
        from sbam_api.admin_licenses import joined  # lazy: import cycle

        view, version = joined.put_via_runtime(runtime, user, body, if_match, idempotency_key)
    response.headers["ETag"] = etag(version)
    return view
