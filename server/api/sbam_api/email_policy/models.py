"""Tenant email-domain policy tables (RED packet §2). SECURITY AUTHORITY, no generic exposure.

* `tenant_email_policy`: one row per tenant that opted in; no row = mode `any` (no lock-out).
* `tenant_email_domain`: the tenant's allowlist, exact normalised A-label domains.
* `platform_email_policy`: platform-wide denied domains no tenant can override (ships empty).

Written only by the reviewed `bam_auth.email_policy_update_v1` routine when routed; the direct
path (`service.py`) writes through the same tenant-scoped repository as every other module.
"""

from datetime import datetime

from sbam_contracts.email_policy import DomainKind, EmailPolicyMode
from sqlalchemy import CheckConstraint, DateTime, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, TenantOwned, utcnow

# What the database accepts as a stored domain (LDH A-labels, two or more): the DOMAIN_SHAPE of the
# contract, kept in sync by test_email_policy_models.
DOMAIN_CHECK = (
    "domain ~ '^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$' "
    "AND length(domain) <= 253 AND domain !~ '\\.[0-9]+$'"
)


class TenantEmailPolicy(TenantOwned, Base):
    __tablename__ = "tenant_email_policy"
    __table_args__ = (
        UniqueConstraint("tenant_id"),  # one policy per tenant; a first-save race fails here
        CheckConstraint(
            "mode IN ('" + "','".join(m.value for m in EmailPolicyMode) + "')", name="mode_valid"
        ),
    )

    mode: Mapped[str] = mapped_column(String(16), default=EmailPolicyMode.ANY.value)


class TenantEmailDomain(TenantOwned, Base):
    __tablename__ = "tenant_email_domain"
    __table_args__ = (
        UniqueConstraint("tenant_id", "domain"),
        CheckConstraint(DOMAIN_CHECK, name="domain_shape").ddl_if(dialect="postgresql"),
        CheckConstraint(
            "kind IN ('" + "','".join(k.value for k in DomainKind) + "')", name="kind_valid"
        ),
    )

    domain: Mapped[str] = mapped_column(String(253))
    kind: Mapped[str] = mapped_column(String(16))


class PlatformEmailPolicy(Base):
    """Denied domains for every tenant. No tenant column; edited by operators only (none ship).

    OPERATIONS: this is a read-only platform catalog, so `domain` AND `reason` are readable by every tenant
    principal. Keep `reason` generic: no tenant or customer names, no ticket text."""

    __tablename__ = "platform_email_policy"
    __table_args__ = (
        CheckConstraint(DOMAIN_CHECK, name="domain_shape").ddl_if(dialect="postgresql"),
    )

    domain: Mapped[str] = mapped_column(String(253), primary_key=True)
    reason: Mapped[str | None] = mapped_column(String(255))
    added_by: Mapped[str | None] = mapped_column(String(255))
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
