"""Token-cap writers on the joined customer command. Not mounted by default: a route uses these only
when `app.state.joined_commands` is set (see `identity/joined_runtime.py`)."""

import uuid

from sbam_contracts.budget import BudgetCaps, BudgetState, ProjectTokenCaps, RaiseCap
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects.joined import require_fde_active
from sbam_api.token_budget import service


def put_caps_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    caps: BudgetCaps,
    if_match: str | None,
    key: str | None,
) -> ProjectTokenCaps:
    """Replace a project's caps (Admin). The audit row shares the command's operation id; the
    first-save race loser is a precise 412."""
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> ProjectTokenCaps:
        return service.apply_put_caps(
            session, user, project_id, caps, if_match, correlation_id=operation, in_command=True
        )

    return run_joined(
        runtime,
        user,
        business,
        command="token_caps_put",
        payload=[str(project_id), caps.model_dump(), if_match],
        key=operation,
    )


def raise_cap_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: RaiseCap,
    key: str | None,
    *,
    role: SessionRole,
) -> BudgetState:
    """Raise one scope's cap for one build, once (Admin or FDE). A second raise of the same build is
    refused 409 AFTER the command committed: its TOKEN_CAP_RAISE_REFUSED audit row (and the journal)
    are part of that commit. The FDE writer runs on the tenant-context lease (no per-project lease);
    its assignment and the project's active state are re-verified here under FOR SHARE locks."""
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> tuple[BudgetState | None, Exception | None]:
        if role is SessionRole.FDE:
            require_fde_active(session, user, project_id)
        return service.apply_raise_cap(
            session, user, project_id, body, correlation_id=operation, in_command=True
        )

    state, refusal = run_joined(
        runtime,
        user,
        business,
        command="token_cap_raise_" + role.name.lower(),
        payload=[str(project_id), body.model_dump(mode="json")],
        key=operation,
        role=role,
    )
    if refusal is not None:
        raise refusal
    if state is None:  # unreachable: no state means a refusal
        raise RuntimeError("raise produced neither a state nor a refusal")
    return state
