"""Protected approval persistence; delivery and credential material never belongs here (#1339)."""

from datetime import datetime
from uuid import UUID

from sbam_contracts.account_approval import ApprovalState
from sqlalchemy import JSON, CheckConstraint, DateTime, Index, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, TenantOwned, status_check


class IdentityRecord(TenantOwned):
    __tenant_fk__ = False  # reviewed exception: nullable platform scope (test_scope_lineage)
    # NULL is exclusively the internal operator scope, never a wildcard tenant.
    tenant_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True, index=True)  # type: ignore[assignment]


class AccountApproval(IdentityRecord, Base):
    __tablename__ = "account_approvals"
    __table_args__ = (
        status_check(ApprovalState, "state"),
        CheckConstraint("attempts BETWEEN 0 AND 3", name="attempts_range"),
        CheckConstraint("length(code_digest) = 64", name="digest_length"),
        CheckConstraint("length(request_fingerprint) = 64", name="fingerprint_length"),
        CheckConstraint("key_version >= 1", name="key_version_positive"),
        CheckConstraint("state != 'LOCKED' OR attempts = 3", name="locked_attempts"),
        CheckConstraint("state != 'PENDING' OR attempts < 3", name="pending_attempts"),
    )

    actor_id: Mapped[UUID] = mapped_column(Uuid)
    actor_sub: Mapped[str] = mapped_column(String(255))
    session_id: Mapped[str] = mapped_column(String(255))
    approval_email: Mapped[str] = mapped_column(String(254))
    request_snapshot: Mapped[dict[str, object]] = mapped_column(JSON)
    code_digest: Mapped[str] = mapped_column(String(64))
    key_version: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(20), default=ApprovalState.PENDING.value)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_fingerprint: Mapped[str] = mapped_column(String(64))


# The actor/session are part of idempotency ownership. Separate NULL-scope uniqueness works
# on PostgreSQL and SQLite without inventing a tenant or relying on NULLS NOT DISTINCT.
for platform in (False, True):
    predicate = (
        AccountApproval.tenant_id.is_(None) if platform else AccountApproval.tenant_id.is_not(None)
    )
    columns = [] if platform else [AccountApproval.tenant_id]
    Index(
        "uq_account_approvals_" + ("operator" if platform else "tenant") + "_request",
        *columns,
        AccountApproval.actor_id,
        AccountApproval.session_id,
        AccountApproval.idempotency_key,
        unique=True,
        postgresql_where=predicate,
        sqlite_where=predicate,
    )


def validate_approval(mapper: object, connection: object, row: AccountApproval) -> None:
    """Use existing contracts; arbitrary delivery payloads never become snapshots."""
    from sbam_contracts.account_approval import PrivilegedAccountIntent

    intent = PrivilegedAccountIntent.model_validate(row.request_snapshot)
    if intent.tenant_id != row.tenant_id:
        raise ValueError("approval scope does not match request")
    if row.expires_at.utcoffset() is None:
        raise ValueError("approval expiry requires a time zone")
    if not row.actor_sub or not row.session_id or not row.approval_email or not row.idempotency_key:
        raise ValueError("approval binding is incomplete")
    for value in (row.code_digest, row.request_fingerprint):
        if len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
            raise ValueError("approval digest must be SHA256 hexadecimal")
    row.request_snapshot = intent.model_dump(mode="json")


def immutable_binding(mapper: object, connection: object, row: IdentityRecord) -> None:
    """ORM guard; the migration separately protects raw SQL."""
    from sqlalchemy import inspect

    mutable = {
        "state",
        "checkpoint",
        "attempts",
        "updated_at",
        "row_version",
        "lease_owner",
        "lease_until",
        "lease_fence",
        "next_attempt_at",
        "last_error_code",
        "idp_subject",
    }
    record = inspect(row)
    if record is None:
        raise TypeError("identity record is not mapped")
    if any(attr.history.has_changes() for attr in record.attrs if attr.key not in mutable):
        raise ValueError("identity request binding is immutable")
    if "idp_subject" in record.attrs:
        history = record.attrs.idp_subject.history
        if history.has_changes() and history.deleted and history.deleted[0] is not None:
            raise ValueError("operation identity is immutable")


from sqlalchemy import event  # noqa: E402

event.listen(AccountApproval, "before_insert", validate_approval)
event.listen(AccountApproval, "before_update", immutable_binding)
