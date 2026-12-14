# ruff: noqa: E501
"""Tenant email-domain policy (RED packet P1), Tenant Admin only.

GET /api/v1/admin/org/email-policy         -> mode + allowlist, ETag
PUT /api/v1/admin/org/email-policy         -> replace; `If-Match` required; step-up (ACR 2, 5 min); audited
GET /api/v1/admin/org/email-policy/impact  -> pending invitations and members the policy would not admit
"""

from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response
from sbam_contracts.email_policy import EmailPolicyImpact, EmailPolicyPut, EmailPolicyView
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, admin
from sbam_api.core.conventions import etag
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions
from sbam_api.email_policy import service
from sbam_api.identity.assurance import require_assurance

router = APIRouter(tags=["email-policy"])

ASSURANCE_MAX_AGE = (
    300  # the privileged-approval policy: ACR 2, authenticated in the last 5 minutes
)

Admin = Annotated[CurrentUser, Depends(admin)]


def db(request: Request) -> Iterator[Session]:
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]


@router.get("/admin/org/email-policy")
def get_policy(user: Admin, session: Db, response: Response, request: Request) -> EmailPolicyView:
    runtime = runtime_for(request.app.state)
    if runtime is None:
        view, version = service.get(session, user)
    else:
        from sbam_api.email_policy import joined  # lazy: import cycle

        view, version = joined.get_via_runtime(runtime, user)
    response.headers["ETag"] = etag(version)
    return view


@router.get("/admin/org/email-policy/impact")
def get_impact(user: Admin, session: Db, request: Request) -> EmailPolicyImpact:
    runtime = runtime_for(request.app.state)
    if runtime is None:
        return service.impact(session, user)
    from sbam_api.email_policy import joined  # lazy: import cycle

    return joined.impact_via_runtime(runtime, user)


@router.put("/admin/org/email-policy")
def put_policy(
    body: EmailPolicyPut,
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> EmailPolicyView:
    require_assurance(user, minimum=2, max_age=ASSURANCE_MAX_AGE)
    runtime = runtime_for(request.app.state)
    if runtime is None:
        view, version = service.put(session, user, body, if_match)
    else:
        from sbam_api.email_policy import joined  # lazy: import cycle

        view, version = joined.put_via_runtime(runtime, user, body, if_match, idempotency_key)
    response.headers["ETag"] = etag(version)
    return view
