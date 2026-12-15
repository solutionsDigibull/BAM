"""Tenant-scoped access to the tenant email-domain policy (direct path)."""

import uuid
from collections.abc import Sequence
from typing import Any

from sbam_contracts.email_policy import EmailPolicyMode
from sqlalchemy import select, text
from sqlalchemy.engine import Row
from sqlalchemy.orm import Session

from sbam_api.db.repository import TenantScopedRepository
from sbam_api.email_policy.models import PlatformEmailPolicy, TenantEmailDomain, TenantEmailPolicy
from sbam_api.identity.models import User
from sbam_api.invitations.models import Invitation


class PolicyRepository(TenantScopedRepository[TenantEmailPolicy]):
    model = TenantEmailPolicy

    def row(self, *, for_update: bool = False) -> TenantEmailPolicy | None:
        query = self._scoped()
        return self.session.scalars(query.with_for_update() if for_update else query).first()


class DomainRepository(TenantScopedRepository[TenantEmailDomain]):
    model = TenantEmailDomain

    def all(self) -> list[TenantEmailDomain]:
        query = self._scoped().order_by(TenantEmailDomain.domain)
        return list(self.session.scalars(query))


def platform_denied(session: Session) -> frozenset[str]:
    """The platform denylist (not tenant-owned, no tenant column)."""
    return frozenset(session.scalars(select(PlatformEmailPolicy.domain)))


def mode_of(row: TenantEmailPolicy | None) -> EmailPolicyMode:
    return EmailPolicyMode.ANY if row is None else EmailPolicyMode(row.mode)


def lock_tenant(session: Session, tenant_id: uuid.UUID, *, shared: bool) -> None:
    """The same per-tenant advisory lock the routines take (Postgres only)."""
    if session.get_bind().dialect.name != "postgresql":
        return
    fn = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
    session.execute(
        text(f"SELECT {fn}(hashtextextended('bam.email_policy:' || :t, 0))"),
        {"t": str(tenant_id)},
    )


def pending_invitations(session: Session, tenant_id: uuid.UUID) -> list[Invitation]:
    query = select(Invitation).where(
        Invitation.tenant_id == tenant_id,
        Invitation.deleted_at.is_(None),
        Invitation.state == "PENDING",
    )
    return list(session.scalars(query))


def live_members(session: Session, tenant_id: uuid.UUID) -> list[User]:
    query = select(User).where(
        User.tenant_id == tenant_id,
        User.deleted_at.is_(None),
        User.status.in_(("ACTIVE", "INVITED")),
    )
    return list(session.scalars(query))


# ---- routed path: the reviewed `bam_auth` routines ----


def routed_read(session: Session) -> Sequence[Row[Any]]:
    return session.execute(text("SELECT * FROM bam_auth.email_policy_read_v1()")).all()


def routed_update(
    session: Session,
    *,
    mode: str,
    domains: list[str],
    kinds: list[str],
    version: int,
    actor: str,
    correlation: str,
) -> None:
    session.execute(
        text(
            "SELECT * FROM bam_auth.email_policy_update_v1("
            ":mode, CAST(:domains AS text[]), CAST(:kinds AS text[]), :version, :actor, :corr)"
        ),
        {
            "mode": mode,
            "domains": domains,
            "kinds": kinds,
            "version": version,
            "actor": actor,
            "corr": correlation,
        },
    ).one()


def routed_impact(session: Session) -> Sequence[Row[Any]]:
    return session.execute(text("SELECT * FROM bam_auth.email_policy_impact_v1()")).all()


def routed_check(session: Session, email: str) -> object:
    """Postgres only: the routine admits by default (no policy row or `any` mode), so a non-Postgres
    caller (tests, dev without routing) gets the same no-op admit `lock_tenant` gives for its
    lock."""
    if session.get_bind().dialect.name != "postgresql":
        return True
    return session.execute(text("SELECT bam_auth.email_policy_check_v1(:e)"), {"e": email}).scalar()
