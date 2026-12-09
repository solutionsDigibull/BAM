"""First real business mutation through the joined customer command (objective #3).

`create_project_joined` runs project insert + project audit + the security journal/lease update in
ONE commit owned by `JoinedCustomerCommand`; a revoked/expired session commits only the security
denial and the project is never written. Not mounted by default (see `joined_runtime` boundary)."""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sbam_contracts.api import ErrorCode
from sbam_contracts.projects import ProjectCreate
from sbam_contracts.state_machines import Actor
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.identity.joined_commands import CommandReceipt
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.request_adapters import CustomerAdapterUnavailableError, CustomerSessionPorts
from sbam_api.identity.session_policy import Activity, SessionRole
from sbam_api.identity.session_transactions import Operation, Outcome, Request, Result
from sbam_api.projects.models import Project
from sbam_api.projects.repository import ProjectRepository
from sbam_api.projects.service import duplicate_name
from sbam_api.state_machine import apply_create
from sbam_api.tenancy.principal_sessions import PrincipalUnavailableError


def create_project_joined(
    ports: CustomerSessionPorts,
    user: CurrentUser,
    body: ProjectCreate,
    *,
    operation_id: str,
    retain_days: int = 30,
) -> CommandReceipt[uuid.UUID]:
    digest = hashlib.sha256(
        json.dumps(body.model_dump(mode="json"), sort_keys=True).encode()
    ).hexdigest()
    request = Request(
        operation_id, ports.context, ports.binding, Operation.EVALUATE, Activity.HUMAN_COMMAND
    )

    def business(session: Session) -> uuid.UUID:
        if ProjectRepository(session, user.context()).name_taken(body.name):
            raise duplicate_name()
        project = Project(**body.model_dump(), created_by=user.keycloak_sub)
        apply_create(
            session,
            user.context(),
            project,
            event="create_project",
            actor=Actor.ADMIN,
            actor_id=str(user.user_id),
            correlation_id=operation_id,
        )
        session.flush()
        return project.id

    def audit(session: Session, req: Request, result: Result) -> None:
        extra: dict[str, Any] = {"outcome": result.outcome.value, "reason": result.reason}
        record(
            session,
            tenant_id=user.tenant_id,
            actor_id=str(user.user_id),
            action="PROJECT_CREATE_COMMAND",
            entity_type="project",
            entity_id=None,
            before=None,
            after=extra,
            correlation_id=operation_id,
        )

    return ports.command(
        request,
        business,
        command_digest=digest,
        retain_until=datetime.now(UTC) + timedelta(days=retain_days),
        audit=audit,
    )


def create_via_runtime(
    runtime: JoinedCommandRuntime, user: CurrentUser, body: ProjectCreate, key: str | None
) -> uuid.UUID:
    """Route entry: fresh pooled COMMAND root -> one joined command -> HTTP mapping. A refused or
    unavailable security state is 401/503; a replay of a committed key is 409 (not re-executed)."""
    operation_id = key or "op-" + uuid.uuid4().hex
    if (
        not 8 <= len(operation_id) <= 128
        or not operation_id.isascii()
        or not operation_id.isprintable()
    ):
        raise ApiError(
            400, ErrorCode.VALIDATION_ERROR, "Idempotency-Key must be 8-128 printable ASCII."
        )
    try:
        session, ports = runtime.open(user, SessionRole.ADMIN)
    except (SQLAlchemyError, CustomerAdapterUnavailableError, PrincipalUnavailableError):
        raise ApiError(401, ErrorCode.UNAUTHENTICATED, "The session is no longer valid.") from None
    try:
        receipt = create_project_joined(ports, user, body, operation_id=operation_id)
    finally:
        session.close()
    outcome = receipt.security.outcome
    if outcome == Outcome.ALLOW and receipt.value is not None:
        return receipt.value
    if outcome == Outcome.REPLAY or outcome == Outcome.CONFLICT:
        raise ApiError(409, ErrorCode.CONFLICT, "This operation was already processed.")
    if outcome == Outcome.DENY:
        raise ApiError(401, ErrorCode.UNAUTHENTICATED, "The session is no longer valid.")
    raise ApiError(503, ErrorCode.SERVICE_UNAVAILABLE, "The change could not be completed; retry.")
