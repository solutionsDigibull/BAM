"""Two read-only status surfaces for the invite/approval UI (docs/security/ui-backend-contracts.md;
AMBER, no new routine/grant).

* `GET /admin/provisioning-operations/{id}`: tenant-scoped, readable by a current same-tenant admin;
  wrong tenant,
  non-owner and nonexistent are ONE concealed 404 (no oracle). Ids and state only: no token, lease
  secret or other tenant's data.
* `GET /admin/smtp/status`: super-admin (admin-portal client); presence flags and the relay's
  last-attempt health. NEVER a password,
  user name, host value or connection string, and never an SMTP error body.
"""

import os
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel
from sqlalchemy import select  # noqa: TID251 - SuperAdmin dev-only platform SMTP health read

from sbam_api.core.auth import CurrentUser, admin, authenticated, super_admin
from sbam_api.core.conventions import not_found
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions
from sbam_api.email.models import EmailOutbox
from sbam_api.identity.provisioning_repository import ProvisioningRepository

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


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def smtp_flags() -> tuple[bool, bool, bool]:
    """(host set, from set, configured) from the worker SMTP env names only; values are never read
    out."""
    host, sender = bool(_env("SBAM_SMTP_HOST")), bool(_env("SBAM_SMTP_FROM"))
    user, password = bool(_env("SBAM_SMTP_USER")), bool(_env("SBAM_SMTP_PASSWORD"))
    relay = _env("SBAM_SMTP_RELAY").lower() == "true"
    creds = (user and password) or relay
    return host, sender, host and sender and creds


def _error_class(last_error: str | None) -> str | None:
    """The masked class only (`permanent:rejected:550` -> `permanent:rejected`); never a provider
    message."""
    if not last_error:
        return None
    return ":".join(last_error.split(":")[:2])[:64]


@router.get("/admin/smtp/status")
def smtp_status(user: SuperAdmin, request: Request) -> SmtpStatus:
    host, sender, configured = smtp_flags()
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
        except Exception:  # noqa: S110 - best-effort probe: no row means unknown
            pass
    elif (
        getattr(request.app.state.settings, "db_routing", "off") != "on"
    ):  # development: the shared session may read the outbox
        try:
            with request_scoped(app_sessions(request.app.state), settle=False) as session:
                row = session.execute(
                    select(
                        EmailOutbox.state,
                        EmailOutbox.sent_at,
                        EmailOutbox.updated_at,
                        EmailOutbox.last_error,
                    )
                    .where(EmailOutbox.state.in_(("SENT", "DEAD")))
                    .order_by(EmailOutbox.updated_at.desc())
                    .limit(1)
                ).first()
                if row is not None:
                    last = LastSend(
                        ok=row.state == "SENT",
                        at=row.sent_at or row.updated_at,
                        error_class=None if row.state == "SENT" else _error_class(row.last_error),
                    )
        except Exception:  # noqa: S110 - best-effort probe: no row means unknown
            pass
    return SmtpStatus(configured=configured, host_set=host, from_set=sender, last_send=last)


class Features(BaseModel):
    disabled: list[str]


@router.get("/features")
def features(user: AnyUser, request: Request, response: Response) -> Features:
    """What this deployment does not offer yet (core/features.py). Names, for the UI to gate on."""
    response.headers["Cache-Control"] = "no-store"
    return Features(disabled=sorted(getattr(request.app.state, "disabled_features", frozenset())))
