"""Claim and checkpoint operations with leases that cannot be reused after expiry (#1339)."""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import or_

from sbam_api.identity.approval_repository import IdentityRepository
from sbam_api.identity.provisioning_models import ProvisioningOperation

NEXT = {"PENDING": "PREPARED", "PREPARED": "ACTIVE", "ACTIVE": "COMPLETE"}


class ProvisioningRepository(IdentityRepository[ProvisioningOperation]):
    model = ProvisioningOperation

    def invitation_creations_for_subject(self, subject: str) -> list[ProvisioningOperation]:
        """At most two scoped bindings: ambiguity denies login, never picks an arbitrary row."""
        return list(
            self.session.scalars(
                self._scoped(include_deleted=True)
                .where(
                    ProvisioningOperation.source_kind == "INVITATION",
                    ProvisioningOperation.idp_subject == subject,
                )
                .limit(2)
            )
        )

    def due_ids(self, now: datetime, limit: int = 20) -> list[UUID]:
        """Operations a worker may claim now (bounded, oldest first): unleased, not backed off, not
        spent."""
        if now.utcoffset() is None or not 1 <= limit <= 100:
            raise ValueError("aware clock and bounded batch required")
        return list(
            self.session.scalars(
                self._scoped()
                .where(
                    # approval-issued admin creations are driven like invitations (`step` refuses
                    # an APPROVAL row unless the routed mirror is present, so a non-routed driver
                    # leaves them alone)
                    ProvisioningOperation.source_kind.in_(("INVITATION", "APPROVAL")),
                    ProvisioningOperation.state.in_(tuple(NEXT)),
                    ProvisioningOperation.attempts < 10,
                    or_(
                        ProvisioningOperation.next_attempt_at.is_(None),
                        ProvisioningOperation.next_attempt_at <= now,
                    ),
                    or_(
                        ProvisioningOperation.lease_until.is_(None),
                        ProvisioningOperation.lease_until <= now,
                    ),
                )
                .with_only_columns(ProvisioningOperation.id)
                .order_by(ProvisioningOperation.created_at, ProvisioningOperation.id)
                .limit(limit)
            )
        )

    def claim(
        self, now: datetime, owner: UUID, lease: timedelta, *, operation_id: UUID | None = None
    ) -> ProvisioningOperation | None:
        if now.utcoffset() is None or not timedelta(0) < lease <= timedelta(minutes=5):
            raise ValueError("aware clock and bounded positive lease required")
        query = self._scoped()
        if operation_id is not None:
            query = query.where(ProvisioningOperation.id == operation_id)
        row = self.session.scalars(
            query.where(
                ProvisioningOperation.state.in_(tuple(NEXT)),
                ProvisioningOperation.attempts < 10,
                or_(
                    ProvisioningOperation.next_attempt_at.is_(None),
                    ProvisioningOperation.next_attempt_at <= now,
                ),
                or_(
                    ProvisioningOperation.lease_until.is_(None),
                    ProvisioningOperation.lease_until <= now,
                ),
            )
            .order_by(ProvisioningOperation.created_at, ProvisioningOperation.id)
            .limit(1)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        ).first()
        if row is not None:
            row.lease_fence += 1
            row.attempts += 1
            row.lease_owner = owner
            row.lease_until = now + lease
            self._flush()
        return row

    def checkpoint(
        self,
        operation_id: UUID,
        *,
        owner: UUID,
        fence: int,
        now: datetime,
        state: str,
        subject: str | None = None,
    ) -> bool:
        row = self._leased(operation_id, owner=owner, fence=fence, now=now)
        if row is None:
            return False
        if NEXT.get(row.state) != state:
            raise ValueError("invalid provisioning checkpoint transition")
        if row.idp_subject is None:
            if not subject:
                raise ValueError("disabled identity subject required before PREPARED")
            row.idp_subject = subject
        elif subject is not None and subject != row.idp_subject:
            raise ValueError("operation identity cannot change")
        row.state = state
        row.checkpoint = state
        row.attempts = 0
        row.lease_owner = None
        row.lease_until = None
        row.next_attempt_at = None
        row.last_error_code = None
        self._flush()
        return True

    def _leased(
        self, operation_id: UUID, *, owner: UUID, fence: int, now: datetime
    ) -> ProvisioningOperation | None:
        if now.utcoffset() is None:
            raise ValueError("aware clock required")
        return self.session.scalars(
            self._scoped()
            .where(
                ProvisioningOperation.id == operation_id,
                ProvisioningOperation.lease_owner == owner,
                ProvisioningOperation.lease_fence == fence,
                ProvisioningOperation.lease_until > now,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()

    def retry(
        self,
        operation_id: UUID,
        *,
        owner: UUID,
        fence: int,
        now: datetime,
        delay: timedelta,
        error_code: str,
    ) -> bool:
        """Preserve checkpoint/subject, charge bounded retries, persist fixed codes only."""
        if error_code not in {"IDP_UNAVAILABLE", "IDP_CONFLICT", "DELIVERY_UNAVAILABLE"}:
            raise ValueError("unknown provisioning error code")
        if not timedelta(0) < delay <= timedelta(hours=1):
            raise ValueError("bounded positive retry delay required")
        row = self._leased(operation_id, owner=owner, fence=fence, now=now)
        if row is None:
            return False
        row.last_error_code = error_code
        row.lease_owner = None
        row.lease_until = None
        row.next_attempt_at = now + delay
        if row.attempts >= 10:
            row.state = "FAILED"
        self._flush()
        return True

    def fail_exhausted(self, now: datetime, limit: int = 100) -> list[UUID]:
        """Return IDs to audit in this transaction; never silently reset an exhausted lease."""
        if now.utcoffset() is None or not 1 <= limit <= 100:
            raise ValueError("aware clock and bounded sweep required")
        rows = self.session.scalars(
            self._scoped()
            .where(
                ProvisioningOperation.state.in_(tuple(NEXT)),
                ProvisioningOperation.attempts >= 10,
                or_(
                    ProvisioningOperation.lease_until.is_(None),
                    ProvisioningOperation.lease_until <= now,
                ),
            )
            .order_by(ProvisioningOperation.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        ).all()
        for row in rows:
            row.state = "FAILED"
            row.lease_owner = None
            row.lease_until = None
            row.next_attempt_at = None
            row.last_error_code = "RETRY_EXHAUSTED"
        self._flush()
        return [row.id for row in rows]
