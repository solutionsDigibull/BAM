# ruff: noqa: E501
"""Connection writers (set value, clear value, update entry) on the joined command, on the PRIVATE root.

`project_connections` is a PRIVATE_ACTOR store (sealed secret values): only a PRIVATE principal touches
it. The command therefore runs on the PRIVATE root (`purpose=PRIVATE`, `install_private_authority`), so
the caller's current session authority is held to COMMIT with the write: a value can no longer be stored
after a concurrent logout-all. FDE role, tenant-context lease (no per-project lease); the assignment and
the active project are re-verified FOR SHARE in the same transaction. Not mounted by default.

SECRET HANDLING: `run_joined` journals only sha256(command, payload). The payload of `set_value`
therefore NEVER contains the raw value (a digest of a secret is an offline-guessable fingerprint); it
binds the project, the name and the If-Match. A replay of the same Idempotency-Key with a DIFFERENT
value is therefore refused as a replay (409) and stores nothing, which is the safe outcome."""

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from pydantic import SecretStr
from sbam_contracts.connections import (
    Connection,
    ConnectionTestOutcome,
    ConnectionUpdate,
    ConnectionValueResult,
)
from sqlalchemy.orm import Session

from sbam_api.connections import service
from sbam_api.connections.crypto import KeyRing
from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects.joined import require_fde_active
from sbam_api.tenancy.principal_sessions import PrincipalPurpose


def _run[T](
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    command: str,
    payload: Any,
    key: str | None,
    step: Callable[[Session], T],
) -> T:
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> T:
        require_fde_active(session, user, project_id)
        with operation_correlation(operation):
            return step(session)

    return run_joined(
        runtime,
        user,
        business,
        command=command,
        payload=payload,
        key=operation,
        role=SessionRole.FDE,
        purpose=PrincipalPurpose.PRIVATE,
    )


def set_value_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    name: str,
    raw: SecretStr | str,
    *,
    keyring: KeyRing,
    if_match: str | None,
    key: str | None,
) -> ConnectionValueResult:
    return _run(
        runtime,
        user,
        project_id,
        "connection_set_value",
        [str(project_id), name, if_match],  # never the value
        key,
        lambda s: service.apply_set_value(
            s,
            user.context(project_id),
            str(user.user_id),
            name,
            raw,
            keyring=keyring,
            if_match=if_match,
            in_command=True,
        ),
    )


def clear_value_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    name: str,
    *,
    if_match: str | None,
    key: str | None,
) -> Connection:
    return _run(
        runtime,
        user,
        project_id,
        "connection_clear_value",
        [str(project_id), name, if_match],
        key,
        lambda s: service.apply_clear_value(
            s,
            user.context(project_id),
            str(user.user_id),
            name,
            if_match=if_match,
            in_command=True,
        ),
    )


def update_entry_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    name: str,
    body: ConnectionUpdate,
    *,
    if_match: str | None,
    key: str | None,
) -> Connection:
    return _run(
        runtime,
        user,
        project_id,
        "connection_update_entry",
        [str(project_id), name, body.model_dump(mode="json", exclude_unset=True), if_match],
        key,
        lambda s: service.apply_update_entry(
            s,
            user.context(project_id),
            str(user.user_id),
            name,
            body,
            if_match=if_match,
            in_command=True,
        ),
    )


def record_test_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    name: str,
    outcome: ConnectionTestOutcome,
    *,
    at: datetime,
    value_version: int,
    key: str | None,
) -> Connection:
    """The probe itself (the SSRF-guarded call) already ran, outside any held transaction; this is
    only the write of its result, which does need the caller's current authority held to commit."""
    return _run(
        runtime,
        user,
        project_id,
        "connection_record_test",
        [str(project_id), name, outcome.value, value_version],
        key,
        lambda s: service.apply_record_test(
            s,
            user.context(project_id),
            str(user.user_id),
            name,
            outcome,
            at=at,
            value_version=value_version,
        ),
    )
