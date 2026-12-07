"""A durable, operation-owned identity reservation and fenced execution lease (#1339)."""

from datetime import datetime
from uuid import UUID

from sbam_contracts.account_approval import ProvisioningState
from sqlalchemy import JSON, CheckConstraint, DateTime, Index, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, status_check
from sbam_api.identity.approval_models import IdentityRecord


class ProvisioningOperation(IdentityRecord, Base):
    __tablename__ = "identity_provisioning_operations"
    __table_args__ = (
        status_check(ProvisioningState, "state"),
        CheckConstraint(
            "checkpoint IN ('AWAITING_ACCEPTANCE','PENDING','PREPARED','ACTIVE','COMPLETE')",
            name="checkpoint_valid",
        ),
        CheckConstraint("state = 'FAILED' OR state = checkpoint", name="state_checkpoint"),
        CheckConstraint(
            "(checkpoint IN ('AWAITING_ACCEPTANCE','PENDING') AND idp_subject IS NULL) OR "
            "(checkpoint IN ('PREPARED','ACTIVE','COMPLETE') AND idp_subject IS NOT NULL)",
            name="checkpoint_subject_retained",
        ),
        CheckConstraint("source_kind IN ('APPROVAL', 'INVITATION')", name="source_kind_valid"),
        CheckConstraint("attempts BETWEEN 0 AND 10", name="attempts_range"),
        CheckConstraint("lease_fence >= 0", name="lease_fence_nonnegative"),
        CheckConstraint(
            "(lease_owner IS NULL AND lease_until IS NULL) OR "
            "(lease_owner IS NOT NULL AND lease_until IS NOT NULL AND lease_fence > 0)",
            name="lease_pair",
        ),
        CheckConstraint(
            "(state IN ('AWAITING_ACCEPTANCE', 'PENDING') AND idp_subject IS NULL) OR "
            "(state IN ('PREPARED', 'ACTIVE', 'COMPLETE') AND idp_subject IS NOT NULL) OR "
            "state = 'FAILED'",
            name="checkpoint_subject",
        ),
        CheckConstraint("idp_subject IS NULL OR length(idp_subject) > 0", name="subject_nonempty"),
        Index("uq_identity_provisioning_source", "source_kind", "source_id", unique=True),
        Index("uq_identity_provisioning_marker", "ownership_marker", unique=True),
        Index("ix_identity_provisioning_due", "state", "next_attempt_at"),
    )

    source_kind: Mapped[str] = mapped_column(String(16))
    source_id: Mapped[UUID] = mapped_column(Uuid)
    request_snapshot: Mapped[dict[str, object]] = mapped_column(JSON)
    ownership_marker: Mapped[UUID] = mapped_column(Uuid)
    idp_subject: Mapped[str | None] = mapped_column(String(255), active_history=True)
    state: Mapped[str] = mapped_column(
        String(24), default=ProvisioningState.AWAITING_ACCEPTANCE.value
    )
    checkpoint: Mapped[str] = mapped_column(String(24))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_fence: Mapped[int] = mapped_column(Integer, default=0)
    lease_owner: Mapped[UUID | None] = mapped_column(Uuid)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Fixed internal codes only; never persist arbitrary provider exceptions/responses.
    last_error_code: Mapped[str | None] = mapped_column(String(64))


_INVITATIONS = ProvisioningOperation.source_kind == "INVITATION"
Index(
    "ix_identity_provisioning_invitation_subject",
    ProvisioningOperation.tenant_id,
    ProvisioningOperation.idp_subject,
    postgresql_where=_INVITATIONS,
    sqlite_where=_INVITATIONS,
)


def validate_operation(mapper: object, connection: object, row: ProvisioningOperation) -> None:
    from sbam_contracts.account_approval import PrivilegedAccountIntent
    from sbam_contracts.invitations import InvitationCreate

    if row.checkpoint is None:
        if row.state == "FAILED":
            raise ValueError("failed operation requires an explicit checkpoint")
        row.checkpoint = row.state or ProvisioningState.AWAITING_ACCEPTANCE.value
    if row.source_kind == "APPROVAL":
        intent = PrivilegedAccountIntent.model_validate(row.request_snapshot)
        if intent.tenant_id != row.tenant_id:
            raise ValueError("operation scope does not match request")
        row.request_snapshot = intent.model_dump(mode="json")
    elif row.source_kind == "INVITATION" and row.tenant_id is not None:
        row.request_snapshot = InvitationCreate.model_validate(row.request_snapshot).model_dump(
            mode="json"
        )
    else:
        raise ValueError("invalid operation source or scope")


from sqlalchemy import event  # noqa: E402

from sbam_api.identity.approval_models import immutable_binding  # noqa: E402

event.listen(ProvisioningOperation, "before_insert", validate_operation)
event.listen(ProvisioningOperation, "before_update", immutable_binding)
