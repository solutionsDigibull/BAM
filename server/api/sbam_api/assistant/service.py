"""The FDE's assistant thread, stored per (tenant, user, project) so every device sees the same one.

* Tenant and user come from the token, never the body; another user's thread is invisible.
* The ETag is the row's `row_version`; no row yet reads as version 0, so the first PUT sends
  `If-Match: "0"`. A PUT replaces the whole thread.
* Not audited: it is the user's private scratch chat, not project state (no status changes).
"""

import uuid

from sbam_contracts.projects import AssistantMessage, AssistantThreadPut
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sbam_api.assistant.models import AssistantThread
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conflict import conflict_scope
from sbam_api.core.conventions import check_if_match
from sbam_api.db.repository import StaleRowVersion, TenantScopedRepository


class ThreadRepository(TenantScopedRepository[AssistantThread]):
    model = AssistantThread

    def mine(self, user_id: uuid.UUID, *, for_update: bool = False) -> AssistantThread | None:
        query = self._scoped().where(AssistantThread.user_id == user_id)
        return self.session.scalars(query.with_for_update() if for_update else query).first()


def _view(row: AssistantThread | None) -> tuple[list[AssistantMessage], int]:
    if row is None:
        return [], 0
    return [AssistantMessage.model_validate(m) for m in row.messages], row.row_version


def get(
    session: Session, user: CurrentUser, project_id: uuid.UUID
) -> tuple[list[AssistantMessage], int]:
    return _view(ThreadRepository(session, user.context(project_id)).mine(user.user_id))


def put(
    session: Session,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: AssistantThreadPut,
    if_match: str | None,
) -> tuple[list[AssistantMessage], int]:
    out = apply_put(session, user, project_id, body, if_match)
    session.commit()
    return out


def apply_put(
    session: Session,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: AssistantThreadPut,
    if_match: str | None,
    in_command: bool = False,
) -> tuple[list[AssistantMessage], int]:
    """The replacement, NO commit. Two devices saving at once take turns (the row is locked); the
    other device's first save is a precise 412 (a savepoint under the joined command)."""
    repo = ThreadRepository(session, user.context(project_id))
    row = repo.mine(user.user_id, for_update=True)  # two devices saving at once take turns
    check_if_match(if_match, 0 if row is None else row.row_version)
    after = [m.model_dump(mode="json") for m in body.messages]
    if row is not None and row.messages == after:
        return _view(row)  # nothing to do
    with conflict_scope(session, in_command, StaleRowVersion, (IntegrityError,)):
        if row is None:
            row = repo.add(
                AssistantThread(user_id=user.user_id, messages=after, created_by=str(user.user_id))
            )
        else:
            row.messages = after
            repo.update(row, row.row_version)
    session.flush()
    session.refresh(row)
    return _view(row)
