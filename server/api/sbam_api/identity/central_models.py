"""Central identity authority definitions; not discovered/migrated/enabled yet.

The approved co-located target separates global eligibility and issuer-qualified IdP
sessions from tenant User/grant state and customer app leases. Keycloak retains passwords,
factors and tokens. Immutable binding/monotonic epoch enforcement requires the owning SQL
command/trigger and restricted-role migration; ORM declarations alone are not that proof.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from sbam_api.core.ids import uuid7
from sbam_api.db.base import Base, status_check, utcnow


class _SecurityRevision:
    """Retained authority rows have no soft-delete or generic tenant mutation API."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, server_default=func.now()
    )
    row_version: Mapped[int] = mapped_column(
        Integer, CheckConstraint("row_version >= 1", name="row_version_positive")
    )

    @declared_attr.directive
    def __mapper_args__(cls) -> dict[str, Any]:  # noqa: N805 - SQLAlchemy declared_attr
        return {"version_id_col": cls.row_version}


class IdentityIssuer(_SecurityRevision, Base):
    __tablename__ = "identity_issuers"
    __table_args__ = (
        UniqueConstraint("issuer_uri"),
        UniqueConstraint("issuer_id", "issuer_uri"),
        status_check(("PENDING", "ACTIVE", "RETIRED"), "lifecycle"),
        CheckConstraint(
            "length(issuer_uri) BETWEEN 1 AND 2048 AND octet_length(issuer_uri) <= 2000",
            name="issuer_index_bound",
        ),
        CheckConstraint("config_version >= 1", name="config_version_positive"),
        CheckConstraint("length(client_policy_ref) > 0", name="client_policy_present"),
        CheckConstraint(
            "(lifecycle = 'RETIRED' AND retired_at IS NOT NULL) OR "
            "(lifecycle != 'RETIRED' AND retired_at IS NULL)",
            name="retirement_pair",
        ),
        CheckConstraint("lifecycle = 'PENDING' OR audit_id IS NOT NULL", name="published_audited"),
        Index("ix_identity_issuers_lifecycle", "lifecycle", "issuer_id"),
    )

    issuer_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    issuer_uri: Mapped[str] = mapped_column(String(2048))
    config_version: Mapped[int] = mapped_column(BigInteger)
    client_policy_ref: Mapped[str] = mapped_column(String(255))
    lifecycle: Mapped[str] = mapped_column(String(16))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    audit_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("audit_log.id", ondelete="RESTRICT", deferrable=True, initially="DEFERRED")
    )


class GlobalPrincipal(_SecurityRevision, Base):
    __tablename__ = "global_principals"
    __table_args__ = (
        status_check(("PENDING", "ACTIVE", "DISABLED", "CLOSED"), "account_state"),
        CheckConstraint("principal_security_epoch >= 1", name="security_epoch_positive"),
        CheckConstraint(
            "account_state = 'PENDING' OR audit_id IS NOT NULL", name="effective_state_audited"
        ),
        Index("ix_global_principals_state", "account_state", "principal_id"),
    )

    principal_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    account_state: Mapped[str] = mapped_column(String(16))
    principal_security_epoch: Mapped[int] = mapped_column(BigInteger)
    # Authentication-invalidation horizon (0105): a NEW session family whose issuer-verified
    # auth_time predates this is a stale authentication and is refused at admission. Advanced by
    # logout-everywhere, credential/MFA reset and disable; monotonic (guard_auth_horizon trigger).
    auth_valid_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("'1970-01-01 00:00:00+00'")
    )
    audit_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("audit_log.id", ondelete="RESTRICT", deferrable=True, initially="DEFERRED")
    )


class PrincipalIdentity(_SecurityRevision, Base):
    __tablename__ = "principal_identities"
    __table_args__ = (
        UniqueConstraint("issuer_id", "subject", "principal_id"),
        status_check(("PENDING", "ACTIVE", "RETIRED"), "binding_state"),
        CheckConstraint(
            "length(subject) BETWEEN 1 AND 255 AND octet_length(subject) <= 512",
            name="subject_index_bound",
        ),
        CheckConstraint(
            "binding_state = 'PENDING' OR "
            "(verified_at IS NOT NULL AND evidence_ref IS NOT NULL AND audit_id IS NOT NULL)",
            name="verified_binding",
        ),
        CheckConstraint(
            "evidence_ref IS NULL OR length(evidence_ref) > 0", name="evidence_present"
        ),
        CheckConstraint(
            "(binding_state = 'RETIRED' AND retired_at IS NOT NULL) OR "
            "(binding_state != 'RETIRED' AND retired_at IS NULL)",
            name="retirement_pair",
        ),
        Index("ix_principal_identities_principal", "principal_id", "issuer_id"),
    )

    issuer_id: Mapped[UUID] = mapped_column(
        ForeignKey("identity_issuers.issuer_id", ondelete="RESTRICT"), primary_key=True
    )
    subject: Mapped[str] = mapped_column(String(255), primary_key=True)
    principal_id: Mapped[UUID] = mapped_column(
        ForeignKey("global_principals.principal_id", ondelete="RESTRICT")
    )
    binding_state: Mapped[str] = mapped_column(String(16))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evidence_ref: Mapped[str | None] = mapped_column(String(255))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    audit_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("audit_log.id", ondelete="RESTRICT", deferrable=True, initially="DEFERRED")
    )


class TenantPrincipalBinding(_SecurityRevision, Base):
    __tablename__ = "tenant_principal_bindings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "user_id"], ["users.tenant_id", "users.id"], ondelete="RESTRICT"
        ),
        UniqueConstraint("tenant_id", "user_id", "principal_id"),
        # No UNIQUE(tenant_id,principal_id) until legacy duplicates are adjudicated.
        status_check(("PENDING", "ACTIVE", "RETIRED"), "binding_state"),
        CheckConstraint("binding_revision >= 1", name="binding_revision_positive"),
        CheckConstraint(
            "binding_state = 'PENDING' OR (audit_id IS NOT NULL AND evidence_ref IS NOT NULL)",
            name="verified_binding",
        ),
        CheckConstraint(
            "evidence_ref IS NULL OR length(evidence_ref) > 0", name="evidence_present"
        ),
        CheckConstraint(
            "(binding_state = 'RETIRED' AND retired_at IS NOT NULL) OR "
            "(binding_state != 'RETIRED' AND retired_at IS NULL)",
            name="retirement_pair",
        ),
        Index("ix_tenant_principal_bindings_principal", "principal_id", "tenant_id", "user_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="RESTRICT"), primary_key=True
    )
    user_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    principal_id: Mapped[UUID] = mapped_column(
        ForeignKey("global_principals.principal_id", ondelete="RESTRICT")
    )
    binding_state: Mapped[str] = mapped_column(String(16))
    binding_revision: Mapped[int] = mapped_column(BigInteger)
    evidence_ref: Mapped[str | None] = mapped_column(String(255))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    audit_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("audit_log.id", ondelete="RESTRICT", deferrable=True, initially="DEFERRED")
    )


class GlobalSessionFamily(_SecurityRevision, Base):
    __tablename__ = "global_session_families"
    __table_args__ = (
        UniqueConstraint("issuer_id", "keycloak_sid"),
        UniqueConstraint("family_id", "principal_id"),
        UniqueConstraint("family_id", "principal_id", "issuer_id", "subject", "keycloak_sid"),
        ForeignKeyConstraint(
            ["issuer_id", "subject", "principal_id"],
            [
                "principal_identities.issuer_id",
                "principal_identities.subject",
                "principal_identities.principal_id",
            ],
            ondelete="RESTRICT",
        ),
        status_check(("ACTIVE", "REVOKED"), "state"),
        CheckConstraint("family_generation >= 1", name="family_generation_positive"),
        CheckConstraint(
            "length(keycloak_sid) BETWEEN 1 AND 255 AND octet_length(keycloak_sid) <= 512",
            name="session_index_bound",
        ),
        CheckConstraint(
            "(state = 'REVOKED' AND revoked_at IS NOT NULL) OR "
            "(state = 'ACTIVE' AND revoked_at IS NULL)",
            name="revocation_pair",
        ),
        CheckConstraint(
            "retain_until >= first_observed_at AND "
            "(revoked_at IS NULL OR "
            "(revoked_at >= first_observed_at AND revoked_at <= retain_until))",
            name="retention_window",
        ),
        Index("ix_global_session_families_principal", "principal_id", "state", "family_id"),
        Index("ix_global_session_families_retention", "retain_until"),
    )

    family_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    issuer_id: Mapped[UUID] = mapped_column(Uuid)
    subject: Mapped[str] = mapped_column(String(255))
    principal_id: Mapped[UUID] = mapped_column(Uuid)
    keycloak_sid: Mapped[str] = mapped_column(String(255))
    family_generation: Mapped[int] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(String(16))
    first_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retain_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    audit_id: Mapped[UUID] = mapped_column(
        ForeignKey("audit_log.id", ondelete="RESTRICT", deferrable=True, initially="DEFERRED")
    )


class GlobalSecurityOperation(_SecurityRevision, Base):
    __tablename__ = "global_security_operations"
    __table_args__ = (
        UniqueConstraint("principal_id", "operation_kind", "request_key"),
        ForeignKeyConstraint(
            ["family_id", "principal_id"],
            ["global_session_families.family_id", "global_session_families.principal_id"],
            ondelete="RESTRICT",
        ),
        status_check(("PENDING", "COMMITTED", "DENIED"), "state"),
        status_check(("DISABLE_PRINCIPAL", "REVOKE_ALL", "REVOKE_FAMILY"), "operation_kind"),
        CheckConstraint("length(request_key) > 0", name="request_present"),
        CheckConstraint("length(intent_fingerprint) = 64", name="intent_digest"),
        CheckConstraint(
            "(operation_kind = 'REVOKE_FAMILY' AND family_id IS NOT NULL) OR "
            "(operation_kind != 'REVOKE_FAMILY' AND family_id IS NULL)",
            name="family_scope_pair",
        ),
        CheckConstraint(
            "(state = 'PENDING' AND result_fingerprint IS NULL AND audit_id IS NULL) OR "
            "(state != 'PENDING' AND result_fingerprint IS NOT NULL "
            "AND length(result_fingerprint) = 64 AND audit_id IS NOT NULL)",
            name="terminal_result_audited",
        ),
        CheckConstraint("retain_until >= created_at", name="retention_window"),
        Index(
            "ix_global_security_operations_principal", "principal_id", "created_at", "operation_id"
        ),
    )

    operation_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    principal_id: Mapped[UUID] = mapped_column(
        ForeignKey("global_principals.principal_id", ondelete="RESTRICT")
    )
    family_id: Mapped[UUID | None] = mapped_column(Uuid)
    operation_kind: Mapped[str] = mapped_column(String(32))
    request_key: Mapped[str] = mapped_column(String(255))
    intent_fingerprint: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16))
    result_fingerprint: Mapped[str | None] = mapped_column(String(64))
    retain_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    audit_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("audit_log.id", ondelete="RESTRICT", deferrable=True, initially="DEFERRED")
    )
