"""`tenants` (platform-level, super-admin) and `users` (the Keycloak mirror) (TD §7, §8.2, E2.3)."""

import uuid
from datetime import datetime

from sbam_contracts.identity import TenantStatus, UserStatus
from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.core.ids import uuid7
from sbam_api.db.base import Base, TenantOwned, status_check, utcnow


class Tenant(Base):
    """The one table without `tenant_id`: a tenant is the scope. Only super-admin reads it."""

    __tablename__ = "tenants"
    __table_args__ = (status_check(TenantStatus),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    name: Mapped[str] = mapped_column(String(120))
    keycloak_org_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(20), default=TenantStatus.ACTIVE.value)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    created_by: Mapped[str | None] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, server_default=func.now()
    )
    row_version: Mapped[int] = mapped_column(Integer)
    __mapper_args__ = {"version_id_col": row_version}  # noqa: RUF012 - stale write: 412


# Names are unique ignoring case; the contract already trimmed them.
Index("uq_tenants_name_ci", func.lower(Tenant.name), unique=True)


class User(TenantOwned, Base):
    """One row per Keycloak subject, refreshed from the token. `id` is the subject's UUID.

    An invited user's row exists before their first login (status INVITED)."""

    __tablename__ = "users"
    __table_args__ = (
        status_check(UserStatus),
        UniqueConstraint("tenant_id", "id"),  # also the exact-scope key for tenant lineage
        # An account (Keycloak subject) has at most one membership row per tenant (0097).
        UniqueConstraint("tenant_id", "keycloak_sub", name="uq_users_tenant_keycloak_sub"),
        Index("ix_users_keycloak_sub", "keycloak_sub"),
    )

    keycloak_sub: Mapped[str] = mapped_column(String(64))
    email: Mapped[str | None] = mapped_column(String(254))
    display_name: Mapped[str | None] = mapped_column(String(255))
    portal_roles: Mapped[list[str]] = mapped_column(
        ARRAY(String(40)).with_variant(JSON(), "sqlite"), default=list
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_session_id: Mapped[str | None] = mapped_column(String(64))  # Keycloak `sid`
    status: Mapped[str] = mapped_column(String(20), default=UserStatus.ACTIVE.value)
    # The outbox for Keycloak (A-13): set in the transaction that changes status or roles, cleared
    # once Keycloak agrees. `idp_synced_roles` is what Keycloak held when the first unconfirmed
    # change was made.
    idp_sync_pending_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idp_synced_roles: Mapped[list[str] | None] = mapped_column(
        ARRAY(String(40)).with_variant(JSON(), "sqlite")
    )
    # Server-authoritative "logout everywhere" horizon (M6): no session whose authentication is
    # older than this may be enrolled or continue. Set by logout-all, password/MFA reset,
    # deactivation and role changes.
    sessions_valid_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "ix_users_idp_sync_pending",
    User.idp_sync_pending_at,
    postgresql_where=User.idp_sync_pending_at.is_not(None),
)


class RevokedSession(Base):
    """A Keycloak session (`sid`) that signed out (A-32, #458). The API verifies access tokens
    offline until `exp`, so without this a token copied before sign-out keeps working for up to
    five minutes. Not tenant data: the `sid` is unguessable and is only ever looked up by itself.
    A row is only needed until the tokens of that session have expired; `revoke` sweeps the rest."""

    __tablename__ = "revoked_sessions"
    __table_args__ = (Index("ix_revoked_sessions_expires_at", "expires_at"),)

    sid: Mapped[str] = mapped_column(String(64), primary_key=True)
    keycloak_sub: Mapped[str] = mapped_column(String(255))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


# Model discovery imports identity.models; keep the separate persistence slice discoverable.
# Additive retained security schema; no session enforcement/routes enabled by discovery.
from sbam_api.identity import central_models as central_models  # noqa: E402
from sbam_api.identity import session_models as session_models  # noqa: E402
from sbam_api.identity.approval_models import AccountApproval as AccountApproval  # noqa: E402
from sbam_api.identity.provisioning_models import (  # noqa: E402
    ProvisioningOperation as ProvisioningOperation,
)


class UserSession(TenantOwned, Base):
    """One enrolled browser/device session of a customer account (M6), keyed by issuer + `sid`.

    The server decides expiry: idle and absolute limits snapshotted from the role policy at
    enrollment; `last_activity_at` moves only on classified human activity; `revoked_at` is final.
    """

    __tablename__ = "user_sessions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "issuer", "keycloak_sid"),
        Index("ix_user_sessions_subject", "tenant_id", "issuer", "subject"),
        CheckConstraint("idle_seconds > 0 AND absolute_seconds >= idle_seconds", name="limits"),
        CheckConstraint("role IN ('sbam-fde','sbam-admin','super-admin')", name="role_valid"),
    )

    issuer: Mapped[str] = mapped_column(String(2048))
    subject: Mapped[str] = mapped_column(String(255))
    keycloak_sid: Mapped[str] = mapped_column(String(64))
    client_id: Mapped[str | None] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20))
    authenticated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    step_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idle_seconds: Mapped[int] = mapped_column(Integer)
    absolute_seconds: Mapped[int] = mapped_column(Integer)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[str | None] = mapped_column(String(64))
