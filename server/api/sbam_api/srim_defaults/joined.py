# ruff: noqa: E501
"""Admin SRIM-defaults writers on the joined customer command. Not mounted by default: the route uses these only when
`app.state.joined_commands` is set (see `identity/joined_runtime.py`)."""

import uuid

from sbam_contracts.manifest import SrimDefaultsView, SrimRuntimeDefaults
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.srim_defaults import service


def put_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    body: SrimRuntimeDefaults,
    if_match: str | None,
    key: str | None,
) -> tuple[SrimDefaultsView, int]:
    """Replace the tenant's SRIM defaults under the joined command (ADMIN role, tenant-context lease). The
    audit row shares the command's operation id; the first-save race loser is a precise 412."""
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> tuple[SrimDefaultsView, int]:
        return service.apply_put(
            session, user, body, if_match, correlation_id=operation, savepoint=True
        )

    return run_joined(
        runtime,
        user,
        business,
        command="srim_defaults_put",
        payload=[body.model_dump(mode="json"), if_match],
        key=operation,
    )


def reset_via_runtime(
    runtime: JoinedCommandRuntime, user: CurrentUser, if_match: str | None, key: str | None
) -> tuple[SrimDefaultsView, int]:
    """Back to the ISA14 defaults under the joined command (the tenant's row is deleted)."""
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> tuple[SrimDefaultsView, int]:
        return service.apply_reset(session, user, if_match, correlation_id=operation)

    return run_joined(
        runtime,
        user,
        business,
        command="srim_defaults_reset",
        payload=if_match,
        key=operation,
    )
