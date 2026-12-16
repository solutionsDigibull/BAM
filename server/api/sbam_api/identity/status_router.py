"""Two read-only status surfaces for the invite/approval UI (docs/security/ui-backend-contracts.md;
AMBER, no new routine/grant).

* `GET /admin/provisioning-operations/{id}`: tenant-scoped, readable by a current same-tenant admin;
  wrong tenant,
  non-owner and nonexistent are ONE concealed 404 (no oracle). Ids and state only: no token, lease
  secret or other tenant's data.
* `GET /admin/smtp/status`: super-admin (admin-portal client); presence flags and the relay's
  last-attempt health. NEVER a password,
  user name, host value or connection string, and never an SMTP error body. Configuration is the
  ingest worker's own validated projection (`sbam_api.email.smtp_status`): the API never reads
  `SBAM_SMTP_*` itself, so a stray API-process env var can't be mistaken for a working relay.
"""

import logging
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel
from sbam_contracts.api import ErrorCode

from sbam_api.core.auth import CurrentUser, admin, authenticated, super_admin
from sbam_api.core.conventions import ApiError, not_found
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions
from sbam_api.email.repositories.smtp_status import development_last_delivery
from sbam_api.email.smtp_status import MailStatusUnavailableError
from sbam_api.email.smtp_status import read as read_mail_status
from sbam_api.identity.provisioning_repository import ProvisioningRepository

_log = logging.getLogger(__name__)

router = APIRouter(tags=["identity-status"])
Admin = Annotated[CurrentUser, Depends(admin)]
AnyUser = Annotated[CurrentUser, Depends(authenticated)]
SuperAdmin = Annotated[CurrentUser, Depends(super_admin)]


class ProvisioningStatus(BaseModel):
    operation_id: uuid.UUID
    source_kind: str
    checkpoint: str
    subject_email: str | None
    created_at: datetime
    updated_at: datetime
    fence: int | None


@router.get("/admin/provisioning-operations/{operation_id}")
def provisioning_operation_status(
    operation_id: uuid.UUID, user: Admin, request: Request, response: Response
) -> ProvisioningStatus:
    response.headers["Cache-Control"] = "no-store"
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        op = ProvisioningRepository(session, user.context()).get(operation_id)
        # A2 (owner decision): the CURRENT authorization is a same-tenant admin (the `admin()`
        # guard + the tenant-scoped repository). `created_by` is deliberately not consulted: it
        # holds a user id for some sources and a Keycloak subject for others, and a non-admin
        # initiator cannot reach this route anyway.
        if op is None or op.tenant_id != user.tenant_id:
            raise not_found()
        email: str | None = None
        snapshot = op.request_snapshot
        if isinstance(snapshot, dict):
            value = snapshot.get("email") or snapshot.get("target_email")
            email = value if isinstance(value, str) else None
        return ProvisioningStatus(
            operation_id=op.id,
            source_kind=op.source_kind,
            checkpoint=op.checkpoint,
            subject_email=email,
            created_at=op.created_at,
            updated_at=op.updated_at,
            fence=op.lease_fence or None,
        )


class LastSend(BaseModel):
    # None = unknown (no delivery attempt yet, or the health read is not available to this
    # principal)
    ok: bool | None
    at: datetime | None
    error_class: str | None


class SmtpStatus(BaseModel):
    configured: bool
    host_set: bool
    from_set: bool
    last_send: LastSend


def _error_class(last_error: str | None) -> str | None:
    """The masked class only (`permanent:rejected:550` -> `permanent:rejected`); never a provider
    message."""
    if not last_error:
        return None
    return ":".join(last_error.split(":")[:2])[:64]


@router.get("/admin/smtp/status")
def smtp_status(user: SuperAdmin, request: Request, response: Response) -> SmtpStatus:
    response.headers["Cache-Control"] = "no-store"
    path = os.environ.get("SBAM_SMTP_STATUS_PATH", "").strip()
    if path:
        try:
            snapshot = read_mail_status(Path(path))
            host, sender, configured = snapshot.host_set, snapshot.from_set, snapshot.configured
        except MailStatusUnavailableError:
            raise ApiError(
                503,
                ErrorCode.SERVICE_UNAVAILABLE,
                "SMTP configuration status unavailable",
                headers={"Cache-Control": "no-store"},
            ) from None
    else:
        raise ApiError(
            503,
            ErrorCode.SERVICE_UNAVAILABLE,
            "SMTP configuration status unavailable",
            headers={"Cache-Control": "no-store"},
        )
    last = LastSend(ok=None, at=None, error_class=None)
    sessions = getattr(request.app.state, "operator_sessions", None)
    if (
        sessions is not None and user.session_id
    ):  # the platform channel: operator authority is re-verified inside SQL
        try:
            from sbam_api.identity.repositories import central_authority

            with sessions()() as session:
                seen = central_authority.smtp_health(
                    session,
                    issuer=str(request.app.state.settings.keycloak_issuer),
                    subject=user.keycloak_sub,
                    sid=str(user.session_id),
                )
                session.rollback()
            if seen is not None:
                last = LastSend(ok=seen[0], at=seen[1], error_class=seen[2])
        except Exception:
            _log.warning("SMTP delivery health unavailable")
    elif (
        getattr(request.app.state.settings, "db_routing", "off") != "on"
    ):  # development: the shared session may read the outbox
        try:
            with request_scoped(app_sessions(request.app.state), settle=False) as session:
                row = development_last_delivery(session)
                if row is not None:
                    state, sent_at, updated_at, last_error = row
                    last = LastSend(
                        ok=state == "SENT",
                        at=sent_at or updated_at,
                        error_class=None if state == "SENT" else _error_class(last_error),
                    )
        except Exception:
            _log.warning("SMTP delivery health unavailable")
    return SmtpStatus(configured=configured, host_set=host, from_set=sender, last_send=last)


class Features(BaseModel):
    disabled: list[str]


@router.get("/features")
def features(user: AnyUser, request: Request, response: Response) -> Features:
    """What this deployment does not offer yet (core/features.py). Names, for the UI to gate on."""
    response.headers["Cache-Control"] = "no-store"
    return Features(disabled=sorted(getattr(request.app.state, "disabled_features", frozenset())))
