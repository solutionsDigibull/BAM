"""Keycloak follows the `users` row (A-13).

A role change, a deactivation or the suspension of the user's tenant (#795) commits the row with
`idp_sync_pending_at` set, so the tenant lock is
never held across Keycloak HTTP calls. Keycloak is converged after the commit: `converge_user`
makes it match the row (enabled, roles, sessions revoked), which is idempotent, and clears the mark
only if no newer change replaced it. A failure leaves the mark; `converge_pending` (a relay, every
minute) retries it, so the two never stay apart.
"""

import logging
import uuid
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta

from sbam_contracts.identity import TenantStatus, UserStatus
from sqlalchemy.orm import Session, sessionmaker

from sbam_api.core.auth import UserAdmin
from sbam_api.core.conventions import ApiError
from sbam_api.core.workspace import Workspace
from sbam_api.db.platform_jobs import job_session, run_per_tenant
from sbam_api.identity.models import Tenant, User
from sbam_api.identity.repository import (
    clear_idp_sync,
    open_invite_intents,
    pending_idp_sync,
    user_row_exists,
)

log = logging.getLogger("sbam_api.identity")

# The account's memberships in EVERY tenant (BAM's own records). One Keycloak account serves all,
# so what is true of Keycloak is decided across all of them, never from one tenant's row alone.
MembershipLookup = Callable[[str], Sequence[Workspace]]

RELAY_MIN_AGE = timedelta(seconds=60)  # younger ones are still being converged by their request
RELAY_BATCH = 100


def converge_user(
    sessions: sessionmaker[Session],
    users: UserAdmin,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID | None = None,
    *,
    memberships: MembershipLookup | None = None,
) -> bool:
    """Make Keycloak match the user's row. True when it does (or nothing was pending).

    An account may belong to several tenants. Deactivating it in ONE tenant must not lock it out of
    the others, and removing a role in one must not remove a role another still grants: the account
    stays enabled while ANY other active membership exists, and realm roles are the union over all
    active memberships. If the other memberships cannot be read the sync is NOT done (it returns
    False and the relay retries): never "disable because we could not tell".

    `tenant_id` is the user's tenant, known to the caller; with fixed-LOGIN routing the row is read
    and cleared through that tenant's own JOB principal."""
    with job_session(sessions, "idp sync converge", tenant_id) as session:
        row = session.get(User, user_id)
        if row is None or row.idp_sync_pending_at is None:
            return True
        sub, status, roles = row.keycloak_sub, row.status, list(row.portal_roles)
        own_tenant = row.tenant_id
        stamp, held = row.idp_sync_pending_at, row.idp_synced_roles
        tenant = session.get(Tenant, row.tenant_id)
        # #795: a suspended tenant's sessions end; the account stays enabled, so reactivating the
        # tenant restores access without touching each user.
        suspended = tenant is not None and tenant.status != TenantStatus.ACTIVE
    # No connection or lock is held while Keycloak answers.
    others: list[Workspace] = []
    if memberships is not None:
        try:
            others = [w for w in memberships(sub) if w.tenant_id != own_tenant]
        except Exception:
            log.warning(
                "keycloak sync pending: memberships unreadable", extra={"target": str(user_id)}
            )
            return False
    other_roles = sorted({r for w in others for r in w.roles})
    deactivated = status == UserStatus.DEACTIVATED
    roles_changed = held is not None and sorted(held) != sorted(roles)
    try:
        users.set_enabled(sub, (not deactivated) or bool(others))
        if roles_changed:
            before = sorted({*(held or []), *other_roles})
            after = sorted({*roles, *other_roles})
            if before != after:
                users.set_roles(sub, before, after)
        if deactivated or roles_changed or suspended:
            users.logout(sub)
    except ApiError:
        log.warning("keycloak sync pending", extra={"target": str(user_id)})
        return False
    with job_session(sessions, "idp sync clear mark", tenant_id) as session:
        clear_idp_sync(session, user_id, stamp)
        session.commit()
    return True


def converge_pending(
    sessions: sessionmaker[Session],
    users: UserAdmin,
    now: datetime,
    *,
    memberships: MembershipLookup | None = None,
) -> tuple[int, int]:
    """Converge the users whose mark is older than `RELAY_MIN_AGE`. Returns (done, failed). One
    failing user never stops the others; the next run tries again."""

    def work(tenant: uuid.UUID | None, session: Session) -> tuple[int, int]:
        ids = pending_idp_sync(session, now - RELAY_MIN_AGE, RELAY_BATCH)
        session.rollback()  # no connection or lock is held while Keycloak answers
        done = sum(
            converge_user(sessions, users, user_id, tenant, memberships=memberships)
            for user_id in ids
        )
        return done, len(ids) - done

    # One restricted JOB session per bound tenant: the relay never needs a cross-tenant identity.
    return run_per_tenant(
        sessions,
        "idp sync relay",
        work,
        lambda a, b: (a[0] + b[0], a[1] + b[1]),
        (0, 0),
    )


INVITE_GRACE = timedelta(minutes=5)
INVITE_WINDOW = timedelta(days=2)
INVITE_BATCH = 50


def reconcile_invite_intents(
    session: Session,
    tenant_id: uuid.UUID | None,
    users: UserAdmin,
    before: datetime,
    *,
    close: Callable[[Session, uuid.UUID, str, str, str, str], None],
) -> tuple[int, int]:
    """One tenant's open invite intents (`USER_INVITE_REQUESTED` with no outcome for its operation
    id), older than the grace. Returns (closed, left). NEVER re-drives the provider effect (the
    admin re-invites).

    The only provider account this ever deletes is one PROVEN to belong to the intent:
    `users.find_owned` requires the exact email, exactly one such account, and this operation's
    marker AND this tenant's marker on it. A BAM `users` row for that account means the commit
    actually happened (nothing is deleted; the intent is closed as reconciled). No such account
    closes the intent as failed. A provider outage leaves it for the next tick."""
    done = left = 0
    intents = open_invite_intents(session, before, INVITE_WINDOW, INVITE_BATCH)
    for tenant, operation, email, _roles in intents:
        try:
            owned = users.find_owned(tenant, email, operation)
        except ApiError:
            left += 1  # provider unavailable: unknown, never guessed
            continue
        if owned is None:
            reason = "no provider account for this intent"
            close(session, tenant, operation, email, "USER_INVITE_FAILED", reason)
        elif user_row_exists(session, owned):
            close(session, tenant, operation, email, "USER_INVITE_RECONCILED", "already committed")
        else:
            try:
                users.delete(owned)
            except ApiError:
                left += 1
                continue
            reason = "deleted the provider account"
            close(session, tenant, operation, email, "USER_INVITE_RECONCILED", reason)
        done += 1
    return done, left


def _close_intent(
    session: Session, tenant: uuid.UUID, operation: str, email: str, action: str, reason: str
) -> None:
    from sbam_api.audit.repository import record

    record(
        session,
        tenant_id=tenant,
        actor_id="SYSTEM",
        action=action,
        entity_type="user_invite",
        entity_id=operation,
        before=None,
        after={"operation_id": operation, "email": email, "reason": reason},
        correlation_id="invite-reconcile",
    )
    session.commit()


def reconcile_invites(
    sessions: sessionmaker[Session], users: UserAdmin, now: datetime
) -> tuple[int, int]:
    """Per bound tenant (restricted JOB session), as `converge_pending`: close the invite intents a
    crash or an ambiguous provider failure left open. See `reconcile_invite_intents`."""

    def work(tenant: uuid.UUID | None, session: Session) -> tuple[int, int]:
        return reconcile_invite_intents(
            session, tenant, users, now - INVITE_GRACE, close=_close_intent
        )

    return run_per_tenant(
        sessions,
        "invite reconcile",
        work,
        lambda a, b: (a[0] + b[0], a[1] + b[1]),
        (0, 0),
    )
