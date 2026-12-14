# ruff: noqa: E501
"""The assistant thread writer on the joined customer command, on the PRIVATE-purpose root.

The thread is a PRIVATE_ACTOR store: only a PRIVATE principal may touch it, never COMMAND. The
joined command therefore runs on the PRIVATE root (`purpose=PRIVATE`), which has the narrow own-tenant
authority interface (`install_private_authority`): the caller's current session authority is held to
COMMIT with the private write, so a concurrent logout-all either waits for it or refuses it. FDE role,
tenant-context lease (no per-project lease); the assignment and active project are re-verified FOR
SHARE in the same transaction. Not mounted by default (`app.state.joined_commands`)."""

import uuid

from sbam_contracts.projects import AssistantMessage, AssistantThreadPut
from sqlalchemy.orm import Session

from sbam_api.assistant import service
from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects.joined import require_fde_active
from sbam_api.tenancy.principal_sessions import PrincipalPurpose


def put_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: AssistantThreadPut,
    if_match: str | None,
    key: str | None,
) -> tuple[list[AssistantMessage], int]:
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> tuple[list[AssistantMessage], int]:
        require_fde_active(session, user, project_id)
        return service.apply_put(session, user, project_id, body, if_match, in_command=True)

    return run_joined(
        runtime,
        user,
        business,
        command="assistant_thread_put",
        # The private chat text is hashed into the command digest only; nothing is journaled in clear.
        payload=[str(project_id), body.model_dump(mode="json"), if_match],
        key=operation,
        role=SessionRole.FDE,
        purpose=PrincipalPurpose.PRIVATE,
    )
