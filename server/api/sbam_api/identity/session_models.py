"""Customer session persistence definitions; discovery/migration/adapter not enabled yet.

All security lineage is tenant-owned and retained. Runtime callers must never create their
own authoritative enrollment from these models; verified enrollment and transactional ports
are separate. No raw bearer/refresh tokens, OTPs or credentials are stored.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, TenantOwned, status_check
from sbam_api.identity.session_transactions import COMMITTED_DENIAL_REASONS, TERMINAL_REASONS


class CustomerSecurityEpoch(TenantOwned, Base):
    __tablename__ = "customer_security_epochs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "actor_id"),
        ForeignKeyConstraint(
            ["tenant_id", "actor_id"], ["users.tenant_id", "users.id"], ondelete="RESTRICT"
        ),
        CheckConstraint("security_epoch >= 1", name="epoch_positive"),
        CheckConstraint("deleted_at IS NULL", name="retained"),
    )

    actor_id: Mapped[UUID] = mapped_column(Uuid)
    security_epoch: Mapped[int] = mapped_column(BigInteger, default=1)


class CustomerAdmission(TenantOwned, Base):
    __tablename__ = "customer_session_admissions"
    __table_args__ = (
        status_check(sorted(TERMINAL_REASONS), "terminal_reason"),
        UniqueConstraint("tenant_id", "issuer", "subject", "keycloak_sid"),
        UniqueConstraint("tenant_id", "actor_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "actor_id"], ["users.tenant_id", "users.id"], ondelete="RESTRICT"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "actor_id", "principal_id"],
            [
                "tenant_principal_bindings.tenant_id",
                "tenant_principal_bindings.user_id",
                "tenant_principal_bindings.principal_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["issuer_id", "issuer"],
            ["identity_issuers.issuer_id", "identity_issuers.issuer_uri"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["family_id", "principal_id", "issuer_id", "subject", "keycloak_sid"],
            [
                "global_session_families.family_id",
                "global_session_families.principal_id",
                "global_session_families.issuer_id",
                "global_session_families.subject",
                "global_session_families.keycloak_sid",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("auth_generation >= 1", name="generation_positive"),
        CheckConstraint(
            "principal_security_epoch >= 1 AND family_generation >= 1 "
            "AND tenant_binding_revision >= 1",
            name="captured_central_versions_positive",
        ),
        CheckConstraint(
            "octet_length(issuer) + octet_length(subject) + octet_length(keycloak_sid) <= 2000",
            name="external_binding_index_bound",
        ),
        CheckConstraint(
            "(revoked AND terminal_reason IS NOT NULL) OR "
            "(NOT revoked AND terminal_reason IS NULL)",
            name="terminal_pair",
        ),
        CheckConstraint(
            "length(issuer) BETWEEN 1 AND 2048 AND length(subject) BETWEEN 1 AND 255 "
            "AND length(keycloak_sid) BETWEEN 1 AND 255",
            name="external_binding_present",
        ),
        CheckConstraint("deny_until >= latest_full_auth_at", name="retention_horizon"),
        CheckConstraint("deleted_at IS NULL", name="retained"),
    )

    actor_id: Mapped[UUID] = mapped_column(Uuid)
    principal_id: Mapped[UUID] = mapped_column(Uuid)
    issuer_id: Mapped[UUID] = mapped_column(Uuid)
    family_id: Mapped[UUID] = mapped_column(Uuid)
    # Immutable captured versions, compared under live guards, never FKs to mutable epochs.
    principal_security_epoch: Mapped[int] = mapped_column(BigInteger)
    family_generation: Mapped[int] = mapped_column(BigInteger)
    tenant_binding_revision: Mapped[int] = mapped_column(BigInteger)
    issuer: Mapped[str] = mapped_column(String(2048))
    subject: Mapped[str] = mapped_column(String(255))
    keycloak_sid: Mapped[str] = mapped_column(String(255))
    auth_generation: Mapped[int] = mapped_column(BigInteger, default=1)
    latest_full_auth_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    terminal_reason: Mapped[str | None] = mapped_column(String(64))
    deny_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CustomerSessionLease(TenantOwned, Base):
    __tablename__ = "customer_session_leases"
    __table_args__ = (
        status_check(sorted(TERMINAL_REASONS), "terminal_reason"),
        UniqueConstraint("tenant_id", "actor_id", "id"),
        UniqueConstraint(
            "tenant_id", "admission_id", "auth_generation", "client_id", "context_key"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "actor_id", "admission_id"],
            [
                "customer_session_admissions.tenant_id",
                "customer_session_admissions.actor_id",
                "customer_session_admissions.id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "actor_id"], ["users.tenant_id", "users.id"], ondelete="RESTRICT"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"], ondelete="RESTRICT"
        ),
        CheckConstraint(
            "auth_generation >= 1 AND grant_epoch >= 1 AND recovery_generation >= 1",
            name="epochs_positive",
        ),
        CheckConstraint(
            "initial_auth_at <= created_at AND created_at <= last_interactive_at "
            "AND last_interactive_at <= observed_at",
            name="time_order",
        ),
        CheckConstraint(
            "step_up_at IS NULL OR (step_up_at >= initial_auth_at AND step_up_at <= observed_at)",
            name="step_up_order",
        ),
        CheckConstraint(
            "idle_seconds > 0 AND idle_seconds <= absolute_seconds AND absolute_seconds <= 43200 "
            "AND token_seconds BETWEEN 120 AND 300 AND step_up_seconds BETWEEN 120 AND 300",
            name="cumulative_caps",
        ),
        CheckConstraint(
            "(revoked AND terminal_reason IS NOT NULL) OR "
            "(NOT revoked AND terminal_reason IS NULL)",
            name="terminal_pair",
        ),
        CheckConstraint(
            "length(client_id) > 0 AND length(deployment_id) > 0", name="binding_present"
        ),
        CheckConstraint(
            "(project_id IS NULL AND context_key = 'tenant') OR "
            "(project_id IS NOT NULL AND context_key = 'project:' || CAST(project_id AS VARCHAR))",
            name="context_binding",
        ),
        CheckConstraint("deleted_at IS NULL", name="retained"),
        Index("ix_customer_session_leases_actor", "tenant_id", "actor_id"),
    )

    actor_id: Mapped[UUID] = mapped_column(Uuid)
    admission_id: Mapped[UUID] = mapped_column(Uuid)
    project_id: Mapped[UUID | None] = mapped_column(Uuid)
    # A nonnullable key avoids NULL-distinct unique-index loopholes for tenant context.
    context_key: Mapped[str] = mapped_column(String(64))
    client_id: Mapped[str] = mapped_column(String(255))
    auth_generation: Mapped[int] = mapped_column(BigInteger)
    grant_epoch: Mapped[int] = mapped_column(BigInteger)
    recovery_generation: Mapped[int] = mapped_column(BigInteger)
    deployment_id: Mapped[str] = mapped_column(String(255))
    initial_auth_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_interactive_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    step_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idle_seconds: Mapped[int] = mapped_column(Integer)
    absolute_seconds: Mapped[int] = mapped_column(Integer)
    token_seconds: Mapped[int] = mapped_column(Integer)
    step_up_seconds: Mapped[int] = mapped_column(Integer)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    terminal_reason: Mapped[str | None] = mapped_column(String(64))


class CustomerSessionChallenge(TenantOwned, Base):
    __tablename__ = "customer_session_challenges"
    __table_args__ = (
        UniqueConstraint("tenant_id", "nonce_digest"),
        ForeignKeyConstraint(
            ["tenant_id", "actor_id", "admission_id"],
            [
                "customer_session_admissions.tenant_id",
                "customer_session_admissions.actor_id",
                "customer_session_admissions.id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "actor_id"], ["users.tenant_id", "users.id"], ondelete="RESTRICT"
        ),
        CheckConstraint("prior_generation >= 1", name="generation_positive"),
        CheckConstraint("length(nonce_digest) = 64", name="digest_length"),
        CheckConstraint(
            "length(client_id) > 0 AND length(context_key) > 0", name="challenge_binding"
        ),
        CheckConstraint(
            "started_at < expires_at AND expires_at <= deny_until", name="challenge_window"
        ),
        CheckConstraint(
            "consumed_at IS NULL OR (consumed_at >= started_at AND consumed_at < expires_at)",
            name="consumption_window",
        ),
        CheckConstraint("deleted_at IS NULL", name="retained"),
    )

    actor_id: Mapped[UUID] = mapped_column(Uuid)
    admission_id: Mapped[UUID] = mapped_column(Uuid)
    prior_generation: Mapped[int] = mapped_column(BigInteger)
    client_id: Mapped[str] = mapped_column(String(255))
    context_key: Mapped[str] = mapped_column(String(64))
    nonce_digest: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deny_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CustomerSessionOperation(TenantOwned, Base):
    __tablename__ = "customer_session_operations"
    __table_args__ = (
        status_check(sorted(COMMITTED_DENIAL_REASONS | {"allowed"}), "result_reason"),
        CheckConstraint(
            "(result_outcome = 'allow' AND result_reason = 'allowed') OR "
            "(result_outcome = 'deny' AND result_reason != 'allowed')",
            name="outcome_reason_pair",
        ),
        UniqueConstraint("tenant_id", "actor_id", "operation_id"),
        ForeignKeyConstraint(
            ["tenant_id", "actor_id"], ["users.tenant_id", "users.id"], ondelete="RESTRICT"
        ),
        CheckConstraint("length(fingerprint) = 64", name="fingerprint_length"),
        CheckConstraint(
            "length(operation_id) > 0 AND length(context_key) > 0", name="operation_present"
        ),
        CheckConstraint("result_outcome IN ('allow','deny')", name="committed_outcome"),
        CheckConstraint("result_revision IS NULL OR result_revision >= 1", name="result_revision"),
        CheckConstraint("length(result_reason) > 0", name="reason_present"),
        CheckConstraint(
            "(result_idle_seconds IS NULL AND result_absolute_seconds IS NULL "
            "AND result_token_seconds IS NULL AND result_step_up_seconds IS NULL) OR "
            "(result_idle_seconds IS NOT NULL AND result_absolute_seconds IS NOT NULL "
            "AND result_token_seconds IS NOT NULL AND result_step_up_seconds IS NOT NULL "
            "AND result_idle_seconds > 0 AND result_idle_seconds <= result_absolute_seconds "
            "AND result_absolute_seconds <= 43200 AND result_token_seconds BETWEEN 120 AND 300 "
            "AND result_step_up_seconds BETWEEN 120 AND 300)",
            name="result_caps",
        ),
        CheckConstraint(
            "result_outcome != 'allow' OR "
            "(result_expires_at IS NOT NULL AND result_revision IS NOT NULL "
            "AND result_idle_seconds IS NOT NULL)",
            name="allow_result",
        ),
        CheckConstraint(
            "deny_until >= created_at AND "
            "(result_expires_at IS NULL OR deny_until >= result_expires_at)",
            name="result_retention",
        ),
        CheckConstraint("deleted_at IS NULL", name="retained"),
    )

    actor_id: Mapped[UUID] = mapped_column(Uuid)
    operation_id: Mapped[str] = mapped_column(String(255))
    fingerprint: Mapped[str] = mapped_column(String(64))
    # Closed result fields deliberately provide no JSON payload/token storage channel.
    context_key: Mapped[str] = mapped_column(String(64))
    result_outcome: Mapped[str] = mapped_column(String(16))
    result_reason: Mapped[str] = mapped_column(String(64))
    result_revision: Mapped[int | None] = mapped_column(BigInteger)
    result_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result_idle_seconds: Mapped[int | None] = mapped_column(Integer)
    result_absolute_seconds: Mapped[int | None] = mapped_column(Integer)
    result_token_seconds: Mapped[int | None] = mapped_column(Integer)
    result_step_up_seconds: Mapped[int | None] = mapped_column(Integer)
    deny_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
