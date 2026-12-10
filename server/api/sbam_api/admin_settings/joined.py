# ruff: noqa: E501
"""Admin system-settings writer on the joined customer command. Not mounted by default: the route uses these only when
`app.state.joined_commands` is set (see `identity/joined_runtime.py`)."""

import uuid

from sbam_contracts.admin_settings import SystemSettings, SystemSettingsView
from sqlalchemy.orm import Session

from sbam_api.admin_settings import service
from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.identity.joined_runtime import JoinedCommandRuntime


def put_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    body: SystemSettings,
    if_match: str | None,
    key: str | None,
) -> tuple[SystemSettingsView, int]:
    """Replace the tenant's system settings under the joined command (ADMIN role, tenant-context lease). The
    audit row shares the command's operation id; the first-save race loser is a precise 412."""
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> tuple[SystemSettingsView, int]:
        return service.apply_put(
            session, user, body, if_match, correlation_id=operation, savepoint=True
        )

    return run_joined(
        runtime,
        user,
        business,
        command="admin_settings_put",
        payload=[body.model_dump(mode="json"), if_match],
        key=operation,
    )
