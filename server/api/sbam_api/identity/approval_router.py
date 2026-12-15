# ruff: noqa: E501
"""Privileged-account approval routes for a TENANT admin (ADR 0050): intent and confirm.

Both run as one joined customer command (`run_joined`): the full session/lease/grant authorization, the business
step (`approval_service`) and the audit/journal commit together; no remote call happens in either. Additionally
the caller must hold fresh acr-2 assurance (`require_assurance(minimum=2, max_age=300)`): an insufficient token is
the RFC 9470 step-up 401 BEFORE any database work. The tenant and the target role are server-set (a client body
cannot carry them); the actor, session and mailbox are the verified token's. The OTP appears only in the queued
outbox message to the actor's own mailbox: never in a response, an error, an audit row or a log line.
Super-admin targets are not served here (operator channel). Approvals never fall back to a legacy path: no joined
runtime or no keyring is a 503."""

import threading
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sbam_contracts.account_approval import PrivilegedAccountIntent
from sbam_contracts.api import ErrorCode
from sbam_contracts.identity import Email
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, admin
from sbam_api.core.conventions import ApiError, not_found
from sbam_api.core.joined_mode import runtime_for
from sbam_api.email_policy import service as email_policy
from sbam_api.identity.approval_keyring import ApprovalKeysUnavailableError, keyring_from_env
from sbam_api.identity.approval_mail import code_sender
from sbam_api.identity.approval_otp import TTL, ApprovalKeyring
from sbam_api.identity.approval_service import (
    ApprovalActor,
    Outcome,
    Result,
    confirm,
    request_intent,
)
from sbam_api.identity.assurance import require_assurance
from sbam_api.identity.models import Tenant
from sbam_api.invitations.repository import EmailOutboxRepository
from sbam_api.invitations.router import _config as invitation_config

router = APIRouter(tags=["account-approvals"])


def run_joined(*args: Any, **kwargs: Any) -> Any:
    """`core.joined_command.run_joined`, imported lazily: that module reaches this package's router (cycle)."""
    from sbam_api.core import joined_command

    return joined_command.run_joined(*args, **kwargs)


Admin = Annotated[CurrentUser, Depends(admin)]
_lock = threading.Lock()
ASSURANCE_MAX_AGE = 300
RETRY_AFTER = "3600"


class ApprovalIntentIn(BaseModel):
    """Only what the admin chooses. Tenant, role, actor, session and mailbox are server-derived."""

    model_config = ConfigDict(extra="forbid")

    purpose: Literal["CREATE", "PROMOTE"]
    target_email: Email
    target_user_id: uuid.UUID | None = None
    project_ids: tuple[uuid.UUID, ...] = Field(default=(), max_length=100)


class ApprovalIssued(BaseModel):
    approval_id: uuid.UUID
    expires_in_seconds: int


class ApprovalConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(
        pattern=r"^[0-9]{6}$", repr=False
    )  # never printed; wrapped in SecretStr below


class ApprovalConfirmed(BaseModel):
    state: Literal["CONSUMED"]
    operation_id: uuid.UUID | None  # None when this call only replayed an already consumed intent


def _keyring(request: Request) -> ApprovalKeyring:
    """Loaded once per app from the protected runtime secrets; any failure is a 503 with no detail."""
    with _lock:
        state = request.app.state
        ring = getattr(state, "approval_keyring", None)
        if ring is None:
            try:
                ring = state.approval_keyring = keyring_from_env()
            except ApprovalKeysUnavailableError:
                raise ApiError(
                    503, ErrorCode.SERVICE_UNAVAILABLE, "Account approval is unavailable."
                ) from None
        assert isinstance(ring, ApprovalKeyring)  # noqa: S101
        return ring


def _runtime(request: Request) -> object:
    runtime = runtime_for(request.app.state)
    if runtime is None:
        raise ApiError(503, ErrorCode.SERVICE_UNAVAILABLE, "Account approval is unavailable.")
    return runtime


def _actor(user: CurrentUser) -> ApprovalActor:
    if user.tenant_id is None or not user.session_id or not user.email:
        raise ApiError(401, ErrorCode.UNAUTHENTICATED, "The session is no longer valid.")
    return ApprovalActor(
        user.user_id, user.keycloak_sub, user.session_id, user.email, user.tenant_id
    )


def _key(value: str | None) -> str:
    if (
        value is None
        or not 8 <= len(value) <= 100
        or not value.isascii()
        or not value.isprintable()
    ):
        raise ApiError(
            400, ErrorCode.VALIDATION_ERROR, "Idempotency-Key must be 8-100 printable ASCII."
        )
    return value


@router.post("/admin/account-approvals", status_code=201)
def request_approval(
    body: ApprovalIntentIn,
    user: Admin,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ApprovalIssued:
    require_assurance(user, minimum=2, max_age=ASSURANCE_MAX_AGE)  # step-up 401 before any work
    runtime, keyring, key = _runtime(request), _keyring(request), _key(idempotency_key)
    actor = _actor(user)
    intent = PrivilegedAccountIntent(
        purpose=body.purpose,
        target_email=body.target_email,
        target_role="sbam-admin",
        tenant_id=actor.tenant_id,
        target_user_id=body.target_user_id,
        project_ids=body.project_ids,
    )

    def business(session: Session) -> Result:
        tenant = session.get(Tenant, actor.tenant_id)
        if tenant is None:
            raise not_found()
        send = code_sender(
            EmailOutboxRepository(session, user.context()),
            intent,
            tenant_name=tenant.name,
            created_by=user.keycloak_sub,
        )
        return request_intent(
            session,
            actor,
            intent,
            keyring,
            datetime.now(UTC),
            idempotency_key=key,
            send=send,
            policy_ok=email_policy.routed_allowed,
        )

    result: Result = run_joined(
        runtime,
        user,
        business,
        command="account_approval_request",
        payload=intent.model_dump(mode="json"),
        key=key + ":request",
    )
    if result.outcome in (Outcome.ISSUED, Outcome.REPLAY) and result.approval_id is not None:
        return ApprovalIssued(
            approval_id=result.approval_id, expires_in_seconds=int(TTL.total_seconds())
        )
    raise _refusal(result.outcome)


@router.post("/admin/account-approvals/{approval_id}/confirm")
def confirm_approval(
    approval_id: uuid.UUID,
    body: ApprovalConfirmIn,
    user: Admin,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ApprovalConfirmed:
    require_assurance(user, minimum=2, max_age=ASSURANCE_MAX_AGE)
    runtime, keyring = _runtime(request), _keyring(request)
    actor = _actor(user)
    key = None if idempotency_key is None else _key(idempotency_key) + ":confirm"
    code = SecretStr(body.code)

    def business(session: Session) -> Result:
        return confirm(
            session,
            actor,
            approval_id,
            code,
            keyring,
            datetime.now(UTC),
            invitation_config(request),
            policy_ok=email_policy.routed_allowed,
        )

    result: Result = run_joined(
        runtime,
        user,
        business,
        command="account_approval_confirm",
        payload=str(approval_id),  # never the code
        key=key,
    )
    if result.outcome is Outcome.CONSUMED:
        return ApprovalConfirmed(state="CONSUMED", operation_id=result.operation_id)
    raise _refusal(result.outcome)


def _refusal(outcome: Outcome) -> ApiError:
    """One fixed answer per outcome; none says more than the caller is entitled to know."""
    if outcome is Outcome.REJECTED:
        return ApiError(400, ErrorCode.VALIDATION_ERROR, "The approval code is not correct.")
    if outcome is Outcome.LOCKED:
        return ApiError(423, ErrorCode.RESOURCE_LOCKED, "This approval is locked. Start a new one.")
    if outcome is Outcome.EXPIRED:
        return ApiError(410, ErrorCode.GONE, "This approval has expired. Start a new one.")
    if outcome is Outcome.THROTTLED:
        return ApiError(
            429,
            ErrorCode.RATE_LIMITED,
            "Too many approval attempts. Try again later.",
            headers={"Retry-After": RETRY_AFTER},
        )
    if outcome is Outcome.CONFLICT:
        return ApiError(409, ErrorCode.CONFLICT, "This approval request conflicts with another.")
    return not_found()  # REFUSED, CONCEALED and anything unexpected: the same single 404
