"""Identity queries (E2.3). The functions are not tenant-scoped on purpose; only the identity module
uses them:

* `tenants` is the platform table (super-admin); a tenant is the scope, it has no `tenant_id`.
* The mirror looks a user up by Keycloak subject before the tenant is trusted, then checks that
  the row's tenant matches the token's (TENANT_MISMATCH otherwise).
* An email is unique across the platform, so the invite checks every tenant.

`UserRepository` is the tenant-scoped one the admin user APIs use (E2.4).
"""

import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from sbam_contracts.identity import TenantStatus, UserStatus
from sqlalchemy import ColumnElement, String, and_, cast, delete, func, or_, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from sbam_api.core.auth import ROLE_ADMIN
from sbam_api.db.repository import TenantScopedRepository
from sbam_api.identity.models import RevokedSession, Tenant, User
from sbam_api.identity.provisioning_models import ProvisioningOperation
from sbam_api.invitations.models import Invitation


def list_tenants(session: Session, after: uuid.UUID | None, limit: int) -> list[Tenant]:
    """Oldest first, after the previous page's last id; `limit + 1` rows say another page exists.
    Used by the perf seed tool; the portal's tenant API is gone (#1235)."""
    query = select(Tenant).order_by(Tenant.id).limit(limit + 1)
    if after is not None:
        query = query.where(Tenant.id > after)
    return list(session.scalars(query))


def user_by_sub(
    session: Session, keycloak_sub: str, tenant_id: uuid.UUID | None = None
) -> User | None:
    """The account's membership row IN ONE TENANT. An account may belong to several tenants (0097),
    so a lookup that is not tenant-bound would be ambiguous: it never picks "the first"; with no
    tenant given it answers only when exactly one row exists."""
    query = select(User).where(User.keycloak_sub == keycloak_sub)
    if tenant_id is not None:
        query = query.where(User.tenant_id == tenant_id)
    rows = session.scalars(query.limit(2)).all()
    return rows[0] if len(rows) == 1 else None


def insert_user_if_new(session: Session, values: dict[str, Any]) -> bool:
    """`INSERT … ON CONFLICT DO NOTHING`; True when this call created the row. Any unique conflict
    (the tenant's own row for this subject, or the id already used by another tenant's membership)
    creates nothing: the caller then fails closed instead of adopting someone else's row."""
    dialect = postgresql if session.get_bind().dialect.name == "postgresql" else sqlite
    stmt = dialect.insert(User).values(row_version=1, **values).on_conflict_do_nothing()
    return bool(session.execute(stmt).rowcount)  # type: ignore[attr-defined]


def update_user_if(
    session: Session,
    row: User,
    values: dict[str, Any],
    when: ColumnElement[bool] | None = None,
) -> bool:
    """One atomic `UPDATE users SET <values>, row_version + 1 WHERE id = :id AND <when>`, where
    `when` defaults to "some value differs" (`IS DISTINCT FROM`). True when this call changed the
    row. Parallel requests never fail on `row_version` (#429): in PostgreSQL a second UPDATE waits
    for the first's row lock, re-checks `when` against the committed row and changes nothing, so
    whatever follows a change (an audit event) happens exactly once."""
    if when is None:
        when = or_(*(getattr(User, column).is_distinct_from(v) for column, v in values.items()))
    stmt = (
        update(User)
        .where(User.id == row.id, User.tenant_id == row.tenant_id, when)
        .values(row_version=User.row_version + 1, **values)
        .execution_options(synchronize_session=False)
    )
    return bool(session.execute(stmt).rowcount)  # type: ignore[attr-defined]


def activation_eligible(
    tenant_id: uuid.UUID, email: str, subject: str, now: datetime
) -> ColumnElement[bool]:
    """The `WHEN` of the legacy `INVITED -> ACTIVE` UPDATE (twin of `bam_auth.mirror_login_v1`): the
    verified mailbox equals the row's invited address AND a durable onboarding record exists: an
    ACCEPTED invitation, an unexpired PENDING one, or an ACTIVE/COMPLETE provisioning operation of
    this subject. One statement: the check and the flip cannot be separated (no TOCTOU)."""
    invited = (
        select(Invitation.id)
        .where(
            Invitation.tenant_id == tenant_id,
            func.lower(Invitation.email) == func.lower(User.email),
            Invitation.deleted_at.is_(None),
            or_(
                Invitation.state == "ACCEPTED",
                and_(Invitation.state == "PENDING", Invitation.expires_at > now),
            ),
        )
        .exists()
    )
    provisioned = (
        select(ProvisioningOperation.id)
        .where(
            ProvisioningOperation.tenant_id == tenant_id,
            ProvisioningOperation.source_kind == "INVITATION",
            ProvisioningOperation.idp_subject == subject,
            ProvisioningOperation.checkpoint.in_(("ACTIVE", "COMPLETE")),
            ProvisioningOperation.deleted_at.is_(None),
        )
        .exists()
    )
    return and_(
        User.status == "INVITED", func.lower(User.email) == email.lower(), or_(invited, provisioned)
    )


def consume_direct_invitation(
    session: Session, tenant_id: uuid.UUID, email: str, now: datetime
) -> bool:
    """Single use: the activation that used a PENDING invitation spends it (PENDING -> ACCEPTED) in
    the SAME transaction. A provisioning-backed activation has no PENDING row to spend (0 rows,
    fine)."""
    stmt = (
        update(Invitation)
        .where(
            Invitation.tenant_id == tenant_id,
            func.lower(Invitation.email) == email.lower(),
            Invitation.state == "PENDING",
            Invitation.deleted_at.is_(None),
        )
        .values(state="ACCEPTED", accepted_at=now, row_version=Invitation.row_version + 1)
        .execution_options(synchronize_session=False)
    )
    return bool(session.execute(stmt).rowcount)  # type: ignore[attr-defined]


def email_in_tenant(session: Session, tenant_id: uuid.UUID, email: str) -> bool:
    """True when the caller's own tenant already has this address. Never look across tenants:
    the answer to an invite must not say whether another tenant owns the address (A-05)."""
    found = session.scalar(
        select(User.id).where(User.tenant_id == tenant_id, func.lower(User.email) == email.lower())
    )
    return found is not None


def lock_tenant(session: Session, tenant_id: uuid.UUID) -> None:
    """`SELECT … FOR UPDATE` on the tenant row: role changes in one tenant run one at a time, so
    two admins can't each demote the other and leave no admin."""
    session.execute(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update())


def pending_idp_sync(session: Session, cutoff: datetime, limit: int) -> list[uuid.UUID]:
    """Users whose Keycloak account has not caught up since before `cutoff`, oldest first. Platform
    wide on purpose: the relay serves every tenant and only reads ids."""
    return list(
        session.scalars(
            select(User.id)
            .where(User.idp_sync_pending_at < cutoff)
            .order_by(User.idp_sync_pending_at)
            .limit(limit)
        )
    )


def clear_idp_sync(session: Session, user_id: uuid.UUID, stamp: datetime) -> None:
    """Keycloak agrees with the row as of `stamp`. A bulk UPDATE leaves `row_version` (the ETag)
    alone, and the stamp guard keeps the mark of a change made since."""
    session.execute(
        update(User)
        .where(User.id == user_id, User.idp_sync_pending_at == stamp)
        .values(idp_sync_pending_at=None, idp_synced_roles=None)
    )


class UserRepository(TenantScopedRepository[User]):
    model = User

    def lock_shared(self, ids: Iterable[uuid.UUID]) -> None:
        """Lock these users FOR SHARE in ONE id-ordered statement (the approved R4 order)."""
        wanted = list(ids)
        if wanted:
            self.session.execute(
                self._scoped()
                .where(User.id.in_(wanted))
                .order_by(User.id)
                .with_for_update(read=True)
            ).all()

    def among(self, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, User]:
        rows = self.session.scalars(self._scoped().where(User.id.in_(list(ids))))
        return {row.id: row for row in rows}

    def page(
        self,
        *,
        after: tuple[datetime, uuid.UUID] | None,
        limit: int,
        role: str | None,
        active: bool | None,
    ) -> list[User]:
        """Oldest first, after the `(created_at, id)` of the previous page's last row. Ids are
        Keycloak subjects (random UUIDs), so `id` only breaks ties. `limit + 1` rows tell the
        caller whether another page exists."""
        query = self._scoped()
        if after is not None:
            created, last = after
            query = query.where(
                or_(User.created_at > created, and_(User.created_at == created, User.id > last))
            )
        if role is not None:
            query = query.where(self._has_role(role))
        if active is not None:
            is_active = User.status == UserStatus.ACTIVE.value
            query = query.where(is_active if active else ~is_active)
        ordered = query.order_by(User.created_at, User.id)
        return list(self.session.scalars(ordered.limit(limit + 1)))

    def _has_role(self, role: str) -> ColumnElement[bool]:
        """`role` is one of the fixed portal roles (validated by the caller)."""
        if self.session.get_bind().dialect.name == "postgresql":
            return User.portal_roles.contains([role])
        return cast(User.portal_roles, String).like(f'%"{role}"%')  # SQLite: JSON text

    def other_active_admins(self, user_id: uuid.UUID) -> int:
        # ponytail: filters roles in Python; a tenant has a handful of users, not thousands.
        rows = self.session.scalars(
            self._scoped().where(User.id != user_id, User.status == UserStatus.ACTIVE.value)
        )
        return sum(ROLE_ADMIN in row.portal_roles for row in rows)


def memberships_of_subject(session: Session, keycloak_sub: str) -> list[tuple[Any, ...]]:
    """Legacy (un-routed) membership listing: (tenant, tenant name, user id, roles, status) of the
    subject's undeleted ACTIVE/INVITED rows in ACTIVE tenants. Routed deployments use the reviewed
    platform routine instead; no tenant principal can see another tenant's rows."""
    query = (
        select(User.tenant_id, Tenant.name, User.id, User.portal_roles, User.status)
        .join(Tenant, Tenant.id == User.tenant_id)
        .where(
            User.keycloak_sub == keycloak_sub,
            User.deleted_at.is_(None),
            User.status == UserStatus.ACTIVE.value,
            Tenant.status == TenantStatus.ACTIVE.value,
        )
        .order_by(Tenant.name, User.tenant_id)
        .limit(51)
    )
    rows = [tuple(row) for row in session.execute(query)]
    if len(rows) > 50:  # never a silently truncated list: the caller refuses an overflow
        raise OverflowError("too many workspaces")
    return rows


def tenants_of_subs(session: Session, subs: Iterable[str]) -> dict[str, uuid.UUID]:
    """System job only: the tenant of each Keycloak user id we know (users mirror). A super-admin
    has none, an unknown id is absent, and an account with memberships in SEVERAL tenants is absent
    too (an identity-provider event cannot be attributed to one of them)."""
    wanted = sorted(set(subs))
    if not wanted:
        return {}
    query = select(User.keycloak_sub, User.tenant_id).where(User.keycloak_sub.in_(wanted))
    seen: dict[str, set[uuid.UUID]] = {}
    for sub, tenant in session.execute(query):
        if tenant is not None:
            seen.setdefault(sub, set()).add(tenant)
    return {sub: next(iter(tenants)) for sub, tenants in seen.items() if len(tenants) == 1}


# --- Signed-out sessions (A-32, #458) -------------------------------------------------------------


def session_is_revoked(session: Session, sid: str, now: datetime) -> bool:
    found = session.scalar(
        select(RevokedSession.sid).where(RevokedSession.sid == sid, RevokedSession.expires_at > now)
    )
    return found is not None


def sweep_revoked_sessions(session: Session, now: datetime) -> None:
    session.execute(delete(RevokedSession).where(RevokedSession.expires_at <= now))


def add_revoked_session(
    session: Session, sid: str, keycloak_sub: str, expires_at: datetime
) -> None:
    """Insert the row unless it is there; the caller commits."""
    if session.get(RevokedSession, sid) is None:
        session.add(RevokedSession(sid=sid, keycloak_sub=keycloak_sub, expires_at=expires_at))


INVITE_OUTCOMES = (
    "USER_INVITED",
    "USER_INVITE_SKIPPED",
    "USER_INVITE_FAILED",
    "USER_INVITE_RECONCILED",
)


def open_invite_intents(
    session: Session, committed_before: datetime, window: timedelta, limit: int
) -> list[tuple[uuid.UUID, str, str, list[str]]]:
    """(tenant, operation id, email, roles) of `USER_INVITE_REQUESTED` intents committed before
    the cutoff (inside `window`) that have NO outcome row (`INVITE_OUTCOMES`) carrying the same
    operation id. Rows are tenant-scoped by the caller's session; the operation id alone links an
    intent to its outcome."""
    from sbam_api.audit.models import AuditLog

    rows = session.scalars(
        select(AuditLog)
        .where(
            AuditLog.action == "USER_INVITE_REQUESTED",
            AuditLog.at < committed_before,
            AuditLog.at > committed_before - window,
        )
        .order_by(AuditLog.at)
        .limit(limit * 4)
    ).all()
    out: list[tuple[uuid.UUID, str, str, list[str]]] = []
    for row in rows:
        after = row.after or {}
        operation = after.get("operation_id")
        if row.tenant_id is None or not operation or not after.get("email"):
            continue
        closed = session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.tenant_id == row.tenant_id,
                AuditLog.action.in_(INVITE_OUTCOMES),
                AuditLog.after["operation_id"].as_string() == operation,
            )
        )
        if closed:
            continue
        roles = list(after.get("roles") or [])
        out.append((row.tenant_id, str(operation), str(after["email"]), roles))
        if len(out) >= limit:
            break
    return out


def user_row_exists(session: Session, keycloak_sub: str) -> bool:
    count = select(func.count()).select_from(User).where(User.keycloak_sub == keycloak_sub)
    return bool(session.scalar(count))
