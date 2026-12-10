# ruff: noqa: E501
"""HTTP-facing runner for ONE joined customer command; every migrated writer is a few lines on it.

`run_joined` opens a fresh pooled COMMAND root, runs `fn(session)` as the business callback in the
joined command (one commit with the audit row, lease and journal), and maps the security outcome to
HTTP. Business `ApiError`s (404/409/412...) are returned as values from an isolated savepoint, so a
refused business step commits only the security journal and the client still gets the precise error.
A callback that raises anything else rolls everything back and answers 503 (no payload leaked)."""

import hashlib
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar

from sbam_contracts.api import ErrorCode
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.core.joined_mode import runtime_for  # noqa: F401  (re-export)
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.request_adapters import CustomerAdapterUnavailableError
from sbam_api.identity.session_policy import Activity, SessionRole
from sbam_api.identity.session_transactions import Operation, Outcome, Request, Result
from sbam_api.tenancy.principal_sessions import PrincipalPurpose, PrincipalUnavailableError

T = TypeVar("T")


class JoinedBusinessSession:
    """The business session as seen by an EXISTING service function that ends with `session.commit()`.

    `commit()` becomes `flush()` (the joined command owns the one real commit, together with the audit
    row, the lease and the journal). `rollback()` is refused: a service that rolls back mid-way cannot be
    adapted this way and must be refactored into an `apply_*` function. Everything else is the real
    session, so the same repositories and guards apply. Use ONLY for writers whose single commit is
    their last statement and that have no post-commit step.
    """

    def __init__(self, session: Session) -> None:
        object.__setattr__(self, "_session", session)

    def commit(self) -> None:
        self._session.flush()

    def rollback(self) -> None:
        raise RuntimeError("rollback inside a joined business step is not allowed")

    def close(self) -> None:
        raise RuntimeError("close inside a joined business step is not allowed")

    def __getattr__(self, name: str) -> Any:
        return getattr(self._session, name)


def _unauthenticated() -> ApiError:
    return ApiError(401, ErrorCode.UNAUTHENTICATED, "The session is no longer valid.")


def run_joined[T](
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    fn: Callable[[Session], T],
    *,
    command: str,
    payload: Any,
    key: str | None,
    role: SessionRole = SessionRole.ADMIN,
    project_id: uuid.UUID | None = None,
    retain_days: int = 30,
    commit_as_flush: bool = False,
    purpose: PrincipalPurpose = PrincipalPurpose.COMMAND,
) -> T:
    operation_id = key or "op-" + uuid.uuid4().hex
    if (
        not 8 <= len(operation_id) <= 128
        or not operation_id.isascii()
        or not operation_id.isprintable()
    ):
        raise ApiError(
            400, ErrorCode.VALIDATION_ERROR, "Idempotency-Key must be 8-128 printable ASCII."
        )
    digest = hashlib.sha256(
        json.dumps([command, payload], sort_keys=True, default=str).encode()
    ).hexdigest()
    try:
        session, ports = runtime.open(user, role, project_id, purpose)
    except (SQLAlchemyError, CustomerAdapterUnavailableError, PrincipalUnavailableError):
        refused_open = _unauthenticated()
        refused_open.commit_state = "no"  # type: ignore[attr-defined]  # nothing ran, nothing committed
        raise refused_open from None
    request = Request(
        operation_id, ports.context, ports.binding, Operation.EVALUATE, Activity.HUMAN_COMMAND
    )

    def business(current: Session) -> tuple[str, Any]:
        try:
            with current.begin_nested():
                return ("ok", fn(JoinedBusinessSession(current) if commit_as_flush else current))  # type: ignore[arg-type]
        except ApiError as refused:
            return ("err", refused)

    def audit(current: Session, req: Request, result: Result) -> None:
        record(
            current,
            tenant_id=user.tenant_id,
            actor_id=str(user.user_id),
            action=command.upper() + "_COMMAND",
            entity_type="command",
            entity_id=None,
            before=None,
            after={"outcome": result.outcome.value, "reason": result.reason},
            correlation_id=operation_id,
        )

    try:
        receipt = ports.command(
            request,
            business,
            command_digest=digest,
            retain_until=datetime.now(UTC) + timedelta(days=retain_days),
            audit=audit,
        )
    finally:
        session.close()
    outcome = receipt.security.outcome
    if outcome == Outcome.ALLOW and receipt.value is not None:
        kind, value = receipt.value
        if kind == "err":
            value.commit_state = "yes"  # the security journal committed; the business step refused
            raise value
        return value  # type: ignore[no-any-return]
    state = receipt.security.committed.value  # "no" | "yes" | "unknown": did business commit?
    refused: ApiError
    if outcome in (Outcome.REPLAY, Outcome.CONFLICT):
        refused = ApiError(409, ErrorCode.CONFLICT, "This operation was already processed.")
    elif outcome == Outcome.DENY:
        refused = _unauthenticated()
    else:
        refused = ApiError(
            503, ErrorCode.SERVICE_UNAVAILABLE, "The change could not be completed; retry."
        )
    refused.commit_state = state  # type: ignore[attr-defined]
    raise refused
