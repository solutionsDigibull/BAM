"""Queries on `invitations`. The admin side is tenant-scoped through the base repository (another
tenant's row is a missing row, 404). Accept and expire are the two exceptions, and say so: the
token is the capability, so an anonymous accept finds its row by the token's hash alone."""

from datetime import datetime
from typing import Any

from sbam_contracts.identity import UserStatus
from sbam_contracts.invitations import InvitationState
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from sbam_api.db.repository import TenantScopedRepository
from sbam_api.email.models import EmailOutbox
from sbam_api.identity.models import User
from sbam_api.invitations.models import Invitation

PENDING = InvitationState.PENDING.value


class InvitationRepository(TenantScopedRepository[Invitation]):
    model = Invitation

    def all_rows(self) -> list[Invitation]:
        """The tenant's invitations, newest first."""
        query = self._scoped().order_by(Invitation.id.desc()).limit(500)
        return list(self.session.scalars(query))

    def live_for(self, email: str) -> Invitation | None:
        """The tenant's PENDING invitation for this address (lower-cased), if any."""
        return self.session.scalars(
            self._scoped().where(
                func.lower(Invitation.email) == email.lower(), Invitation.state == PENDING
            )
        ).first()

    def created_since(self, actor: str, since: datetime) -> int:
        """How many invitations `actor` (created_by) made in this tenant since `since`."""
        query = select(func.count(Invitation.id)).where(
            Invitation.tenant_id == self.ctx.tenant_id,
            Invitation.created_by == actor,
            Invitation.created_at > since,
        )
        return int(self.session.scalar(query) or 0)


def accept_by_hash(
    session: Session,
    token_hash: str,
    now: datetime,
    *,
    membership: bool = False,
    email: str | None = None,
) -> dict[str, Any] | None:
    """Flip PENDING -> ACCEPTED in one statement, only if the token matches and has not expired.

    `UPDATE ... WHERE state = 'PENDING' AND expires_at > now RETURNING`: two concurrent accepts of
    one token race on the row, and exactly one gets it back. None for every other case (unknown,
    expired, consumed, revoked), so the caller cannot tell them apart.
    """
    row = session.execute(
        update(Invitation)
        .where(
            Invitation.token_hash == token_hash,
            Invitation.state == PENDING,
            Invitation.expires_at > now,
            Invitation.deleted_at.is_(None),
            # the two kinds never accept each other's tokens; a membership accept must also be the
            # invited address, decided IN the statement so a race cannot consume it for someone else
            Invitation.membership.is_(membership),
            *([Invitation.email == email] if email is not None else []),
        )
        .values(
            state=InvitationState.ACCEPTED.value,
            accepted_at=now,
            updated_at=now,
            row_version=Invitation.row_version + 1,
        )
        .returning(Invitation.id, Invitation.tenant_id, Invitation.email, Invitation.roles)
        .execution_options(synchronize_session=False)
    ).first()
    return None if row is None else dict(row._mapping)


def expire_where(session: Session, *conditions: Any, now: datetime) -> list[dict[str, Any]]:
    """Flip PENDING invitations past their expiry (and matching `conditions`) to EXPIRED."""
    rows = session.execute(
        update(Invitation)
        .where(
            Invitation.state == PENDING,
            Invitation.expires_at <= now,
            Invitation.deleted_at.is_(None),
            *conditions,
        )
        .values(
            state=InvitationState.EXPIRED.value,
            updated_at=now,
            row_version=Invitation.row_version + 1,
        )
        .returning(Invitation.id, Invitation.tenant_id, Invitation.email)
        .execution_options(synchronize_session=False)
    )
    return [dict(r._mapping) for r in rows]


def activate_invited(session: Session, tenant_id: Any, email: str, now: datetime) -> None:
    """Membership: the INVITED users-mirror row for this address in this tenant becomes ACTIVE."""
    session.execute(
        update(User)
        .where(
            User.tenant_id == tenant_id,
            func.lower(User.email) == email.lower(),
            User.status == UserStatus.INVITED.value,
        )
        .values(status=UserStatus.ACTIVE.value, updated_at=now, row_version=User.row_version + 1)
        .execution_options(synchronize_session=False)
    )


class EmailOutboxRepository(TenantScopedRepository[EmailOutbox]):
    model = EmailOutbox

    def by_key(self, idempotency_key: str) -> EmailOutbox | None:
        return self.session.scalars(
            self._scoped().where(EmailOutbox.idempotency_key == idempotency_key)
        ).one_or_none()

    def count_keys_since(self, prefix: str, since: datetime) -> int:
        rows = self.session.scalars(
            select(EmailOutbox.idempotency_key).where(
                EmailOutbox.tenant_id == self.ctx.tenant_id,
                EmailOutbox.idempotency_key.startswith(prefix, autoescape=True),
                EmailOutbox.created_at > since,
            )
        )
        return len(list(rows))
