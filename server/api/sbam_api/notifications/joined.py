"""Notification writers (mark read, one or all) on the joined customer command.

`notifications` is a PRIVATE_ACTOR store (exposure_specs.py: "threads, notifications, connections"),
granted only to the PRIVATE principal, not the default COMMAND one — this mirrors
`connections/joined.py`'s own `purpose=PRIVATE` choice, including not forwarding a `project_id` into
`run_joined` (there is none here: a notification is tenant-wide, not project-scoped). Usable by any
signed-in customer regardless of which of FDE/ADMIN they hold (`SessionRole.ANY`, Imbo
#60208/#60245): marking your own notifications read is not a role-gated action the way a project
write is. `run_joined` journals only `sha256(command, payload)`; the payload below carries ids only,
never notification content."""

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import not_found
from sbam_api.core.joined_command import run_joined
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.notifications.repository import NotificationRepository
from sbam_api.tenancy.principal_sessions import PrincipalPurpose


def _run[T](
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    command: str,
    payload: Any,
    key: str | None,
    step: Callable[[Session], T],
) -> T:
    return run_joined(
        runtime,
        user,
        step,
        command=command,
        payload=payload,
        key=key,
        role=SessionRole.ANY,
        purpose=PrincipalPurpose.PRIVATE,
    )


def read_all_via_runtime(runtime: JoinedCommandRuntime, user: CurrentUser, key: str | None) -> None:
    def business(session: Session) -> None:
        NotificationRepository(session, user.context()).mark_read(user.user_id)

    _run(runtime, user, "notification_read_all", [str(user.user_id)], key, business)


def read_one_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    notification_id: uuid.UUID,
    key: str | None,
) -> None:
    def business(session: Session) -> None:
        repo = NotificationRepository(session, user.context())
        if repo.get_for_user(user.user_id, notification_id) is None:
            raise not_found()  # missing, someone else's, or another tenant's: all the same
        repo.mark_read(user.user_id, notification_id)  # a no-op if already read

    _run(
        runtime,
        user,
        "notification_read_one",
        [str(user.user_id), str(notification_id)],
        key,
        business,
    )
