"""Tenants and the users mirror (TD §8.2, E2.3). The router only maps HTTP onto these.

Tenant creation is atomic across Postgres and Keycloak: the name is checked, the organization is
created, then the row is inserted. A Keycloak failure leaves no row; an insert that loses a race on
the unique name (or fails otherwise) deletes the organization again.

The mirror runs on every tenant user's request (`core.auth.current_user`): the tenant must exist and
be ACTIVE, the user's row is created on first sight (`ON CONFLICT DO NOTHING`, so two tabs make one
row) and refreshed from the token when something changed. A user never moves to another tenant.
`portal_roles` is initialized from the token only for a new subject. Existing users keep the
database grants across all sessions: a signed token must never undo a local role change (E2.4).
`sync` returns them and `core.auth.current_user` intersects them with the token's roles. A demotion
applies on the next request (A-04); a role only the database has is never granted. An INVITED user
becomes ACTIVE on first sight; a DEACTIVATED one gets 401 even with an unexpired token.
"""

import re
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sbam_contracts.api import ErrorCode, FieldError
from sbam_contracts.identity import TenantStatus, UserInvite, UserPatch, UserStatus
from sqlalchemy import text  # noqa: TID251 - one reviewed routine call, fixed SQL
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from sbam_api.audit import repository as audit_repository
from sbam_api.audit.models import AuditLog
from sbam_api.audit.repository import record
from sbam_api.core.auth import (
    ROLE_ADMIN,
    ROLE_FDE,
    ROLE_SUPER_ADMIN,
    CurrentUser,
    SecurityAudit,
    UserAdmin,
    unauthenticated,
)
from sbam_api.core.conventions import (
    ApiError,
    check_if_match,
    decode_cursor,
    encode_cursor,
    guard_privileged_grant,
    not_found,
    parse_limit,
)
from sbam_api.core.ids import uuid7
from sbam_api.core.logging import correlation_id_var
from sbam_api.core.request_session import (
    auth_scoped,
    request_guard_exclusive,
    request_guard_users,
)
from sbam_api.core.workspace import Workspace
from sbam_api.email_policy import service as email_policy
from sbam_api.identity import repository
from sbam_api.identity.idp_sync import converge_user
from sbam_api.identity.keycloak_admin import user_exists
from sbam_api.identity.models import Tenant, User
from sbam_api.identity.provisioning_repository import ProvisioningRepository
from sbam_api.identity.repository import UserRepository

PORTAL_ROLES = (ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_FDE)


def duplicate_name() -> ApiError:
    return ApiError(409, ErrorCode.DUPLICATE_NAME, "A tenant with this name already exists")


def tenant_suspended() -> ApiError:
    return ApiError(403, ErrorCode.TENANT_SUSPENDED, "This tenant is suspended")


def tenant_mismatch() -> ApiError:
    return ApiError(403, ErrorCode.TENANT_MISMATCH, "Your account does not belong to this tenant")


# --- Tenant users (sbam-admin, E2.4) -----------------------------------------------------------
#
# The row is the source of truth. A role change or deactivation is committed with a pending mark
# (a stale row is 412 before anything is saved), then Keycloak is converged outside the tenant
# lock and its sessions revoked. If Keycloak is down the change stays saved and pending, a relay
# retries it (A-13), and the DB status check already refuses a deactivated user.


def last_admin() -> ApiError:
    return ApiError(409, ErrorCode.LAST_ADMIN, "The tenant must keep at least one active admin")


def self_deactivation() -> ApiError:
    return ApiError(
        409,
        ErrorCode.CONFLICT,
        "You can't deactivate your own account",
        "Another admin can deactivate it.",
    )


LIST_ROLES = (ROLE_ADMIN, ROLE_FDE)
AUDIT_MAX_RANGE = timedelta(days=92)
ENTITY_TYPE = re.compile(r"^[a-z_]{1,64}$")


def bad_param(path: str, message: str, code: ErrorCode = ErrorCode.VALIDATION_ERROR) -> ApiError:
    """400 on a query parameter, the same shape as `parse_limit`'s."""
    return ApiError(400, code, "Invalid request", errors=[FieldError(path=path, message=message)])


def list_users(
    session: Session,
    actor: CurrentUser,
    secret: bytes,
    *,
    limit: str | None,
    cursor: str | None,
    role: str | None,
    active: str | None,
) -> tuple[list[User], str | None]:
    """One page of the tenant's users, oldest first, and the cursor of the next page (or None).

    The cursor is signed for this tenant: edited, forged or another tenant's -> INVALID_CURSOR.
    """
    size = parse_limit(limit)
    if role is not None and role not in LIST_ROLES:
        raise bad_param("role", f"must be one of {', '.join(LIST_ROLES)}")
    if active not in (None, "true", "false"):
        raise bad_param("active", "must be true or false")
    tenant = str(actor.tenant_id)
    after = None
    if cursor:
        position = decode_cursor(cursor, tenant, secret)
        try:
            after = (
                datetime.fromisoformat(str(position["created"])),
                uuid.UUID(str(position["id"])),
            )
        except (KeyError, ValueError):
            bad = bad_param("cursor", "invalid or expired cursor", ErrorCode.INVALID_CURSOR)
            raise bad from None
    rows = UserRepository(session, actor.context()).page(
        after=after, limit=size, role=role, active=None if active is None else active == "true"
    )
    if len(rows) <= size:
        return rows, None
    rows = rows[:size]
    last = rows[-1]
    position = {"created": last.created_at.isoformat(), "id": str(last.id)}
    return rows, encode_cursor(position, tenant, secret)


def invite_user(
    session: Session,
    users: UserAdmin,
    actor: CurrentUser,
    body: UserInvite,
    *,
    require_admin_approval: bool = False,
) -> User:
    """Invite `body.email` into the caller's tenant.

    409 USER_EXISTS only when the caller's own tenant has the address (the admin can list those
    users anyway). An address that exists elsewhere in the Keycloak realm (one person, one tenant)
    gets the same 201 a free address gets, and nothing is created: any other answer would tell one
    tenant's admin who is registered in another (A-05). The skipped invite is audited."""
    tenant = session.get(Tenant, actor.tenant_id)
    if tenant is None:
        raise not_found()
    if repository.email_in_tenant(session, tenant.id, body.email):
        raise user_exists()
    email_policy.check_invite(session, actor, body.email)  # the tenant's email-domain policy (422)
    roles = sorted(map(str, body.roles))
    guard_privileged_grant(roles, enabled=require_admin_approval)  # SF-13
    tenant_id, org_id = tenant.id, tenant.keycloak_org_id
    # Only reads so far: end that transaction, so no connection is held across Keycloak (N-02b).
    session.rollback()
    try:
        kc_id = users.invite(tenant_id, org_id, body.email, roles)
    except ApiError as exc:
        if exc.code != ErrorCode.USER_EXISTS:
            raise
        return _skipped_invite(session, actor, body, roles)
    try:
        row = UserRepository(session, actor.context()).add(
            User(
                id=uuid.UUID(kc_id),
                keycloak_sub=kc_id,
                email=body.email,
                portal_roles=roles,
                status=UserStatus.INVITED.value,
                created_by=actor.keycloak_sub,
            )
        )
        _audit(session, actor, "USER_INVITED", row, None, {"email": body.email, "roles": roles})
        _record_direct_invitation(session, actor, tenant_id, body.email, roles)
        session.commit()
    except Exception as exc:
        session.rollback()
        users.delete(kc_id)
        if isinstance(exc, IntegrityError):
            raise user_exists() from None
        raise
    return row


DIRECT_INVITE_TTL = timedelta(days=7)
DIRECT_TOKEN_PREFIX = (
    "kc-direct:"  # noqa: S105 - a prefix, not a secret: never 64 hex, so never a token hash
)


def _record_direct_invitation(
    session: Session, actor: CurrentUser, tenant_id: uuid.UUID, email: str, roles: list[str]
) -> None:
    """The durable onboarding record of a direct admin invite (Keycloak runs the account-setup
    actions, so there is no SBAM accept link). It is an ordinary PENDING invitation with an
    EXPLICIT non-redeemable marker instead of a token hash, an expiry, and the invitee's address;
    first sign-in with that verified mailbox spends it (`repository.consume_direct_invitation`).
    Written in the same transaction as the user.
    """
    from sbam_api.invitations.models import Invitation

    session.add(
        Invitation(
            tenant_id=tenant_id,
            email=email.lower(),
            roles=roles,
            membership=False,
            state="PENDING",
            token_hash=DIRECT_TOKEN_PREFIX + uuid.uuid4().hex,
            expires_at=datetime.now(UTC) + DIRECT_INVITE_TTL,
            resend_count=0,
            created_by=actor.keycloak_sub,
            row_version=1,
        )
    )
    session.flush()


def add_invited_user(
    session: Session,
    actor: CurrentUser,
    kc_id: str,
    email: str,
    roles: list[str],
    operation_id: str | None = None,
) -> User:
    """The invited user's row + audit, flushed, NO commit. IntegrityError -> USER_EXISTS."""
    try:
        with session.begin_nested():
            row = UserRepository(session, actor.context()).add(
                User(
                    id=uuid.UUID(kc_id),
                    keycloak_sub=kc_id,
                    email=email,
                    portal_roles=roles,
                    status=UserStatus.INVITED.value,
                    created_by=actor.keycloak_sub,
                )
            )
            _audit(
                session,
                actor,
                "USER_INVITED",
                row,
                None,
                {
                    "email": email,
                    "roles": roles,
                    **({"operation_id": operation_id} if operation_id else {}),
                },
            )
            session.flush()
    except IntegrityError:
        raise user_exists() from None
    return row


def _skipped_invite(
    session: Session,
    actor: CurrentUser,
    body: UserInvite,
    roles: list[str],
    operation_id: str | None = None,
) -> User:
    """The answer for an address another tenant (or an orphan Keycloak account) already holds: a
    transient row shaped like a fresh invite, never added to the session, so its id resolves to
    404 like any unknown id. Only the audit trail records that the invite did nothing."""
    record(
        session,
        tenant_id=actor.tenant_id,
        actor_id=str(actor.user_id),
        action="USER_INVITE_SKIPPED",
        entity_type="user",
        entity_id=None,
        before=None,
        after={
            "email": body.email,
            "roles": roles,
            **({"operation_id": operation_id} if operation_id else {}),
        },
        correlation_id=correlation_id_var.get() or "unknown",
    )
    session.commit()
    kc_id = uuid7()
    now = datetime.now(UTC)
    return User(
        id=kc_id,
        keycloak_sub=str(kc_id),
        tenant_id=actor.tenant_id,
        email=body.email,
        portal_roles=roles,
        status=UserStatus.INVITED.value,
        created_at=now,
        updated_at=now,
        row_version=1,
    )


def update_user(
    session: Session,
    users: UserAdmin,
    actor: CurrentUser,
    user_id: uuid.UUID,
    body: UserPatch,
    if_match: str | None,
    invalidate: Callable[[str], None] | None = None,
    revoke_sessions: Callable[..., int] | None = None,
    memberships: Callable[[str], Sequence[Workspace]] | None = None,
    require_admin_approval: bool = False,
) -> User:
    """`invalidate(keycloak_sub)` is called after a real role or status change commits: the caller
    drops that user's auth-state cache entries (#670). `revoke_sessions` ends every server-side
    session lease of the user in the SAME transaction as the change (M6): a demotion,
    deactivation or role change never leaves an old session able to act."""
    row, changed = apply_update_user(
        session,
        actor,
        user_id,
        body,
        if_match,
        revoke_sessions=revoke_sessions,
        require_admin_approval=require_admin_approval,
    )
    if not changed:
        return row
    session.commit()  # the tenant lock ends here, before any Keycloak call
    if invalidate is not None:  # roles_changed or status_changed: the no-op case returned above
        invalidate(row.keycloak_sub)
    # False: the relay retries. `memberships` makes the sync account-wide (several tenants).
    converge_user(sessionmaker(bind=session.get_bind()), users, row.id, memberships=memberships)
    return row


def apply_update_user(
    session: Session,
    actor: CurrentUser,
    user_id: uuid.UUID,
    body: UserPatch,
    if_match: str | None,
    *,
    revoke_sessions: Callable[..., int] | None = None,
    require_admin_approval: bool = False,
) -> tuple[User, bool]:
    """The user change, its audit rows and the same-transaction session revocation, NO commit."""
    repo = UserRepository(session, actor.context())
    # Lock protocol (M5): this writer changes the tenant-serialized target user, so it declares it
    # before the first lock; the guard then takes Tenant -> ... -> target user in approved order.
    request_guard_users(user_id)
    request_guard_exclusive("tenant", "users")
    repository.lock_tenant(session, repo.ctx.tenant_id)
    row = repo.get(user_id)
    if row is None:
        raise not_found()
    check_if_match(if_match, row.row_version)
    roles = sorted(map(str, body.roles)) if body.roles is not None else list(row.portal_roles)
    guard_privileged_grant(
        roles, row.portal_roles, enabled=require_admin_approval
    )  # SF-13: no elevation
    status = row.status
    if body.active is False:
        status = UserStatus.DEACTIVATED.value
    elif body.active and row.status == UserStatus.DEACTIVATED:
        # #1136: someone who never signed in goes back to INVITED (they become ACTIVE at their first
        # sign-in, as any invite does); `last_login_at` is set on every sign-in, the first included.
        status = (UserStatus.ACTIVE if row.last_login_at else UserStatus.INVITED).value
    roles_changed, status_changed = roles != row.portal_roles, status != row.status
    if not (roles_changed or status_changed):
        return row, False
    was_admin = row.status == UserStatus.ACTIVE and ROLE_ADMIN in row.portal_roles
    stays_admin = status == UserStatus.ACTIVE and ROLE_ADMIN in roles
    if was_admin and not stays_admin and not repo.other_active_admins(row.id):
        raise last_admin()
    # #1135: an admin never deactivates their own account (it signs them out and locks them out);
    # another admin can. After the last-admin check, so the sole admin still hears LAST_ADMIN.
    if status_changed and status == UserStatus.DEACTIVATED and row.id == actor.user_id:
        raise self_deactivation()

    old_roles, old_status = list(row.portal_roles), row.status
    row.portal_roles, row.status = roles, status
    if row.idp_sync_pending_at is None:
        row.idp_synced_roles = old_roles  # what Keycloak holds until it is told
    row.idp_sync_pending_at = datetime.now(UTC)
    repo.update(row, row.row_version)  # flushed, not committed: a concurrent writer -> 412 here
    if roles_changed:
        _audit(session, actor, "ROLE_CHANGED", row, {"roles": old_roles}, {"roles": roles})
    if status_changed:
        action = "USER_DEACTIVATED" if status == UserStatus.DEACTIVATED else "USER_REACTIVATED"
        _audit(session, actor, action, row, {"status": old_status}, {"status": status})
    if revoke_sessions is not None:
        revoke_sessions(
            session,
            tenant_id=repo.ctx.tenant_id,
            subject=row.keycloak_sub,
            reason="deactivated" if status == UserStatus.DEACTIVATED else "roles_changed",
        )
    return row, True


def _audit(
    session: Session,
    actor: CurrentUser,
    action: str,
    row: User,
    before: dict[str, Any] | None,
    after: dict[str, Any],
) -> None:
    record(
        session,
        tenant_id=row.tenant_id,
        actor_id=str(actor.user_id),
        action=action,
        entity_type="user",
        entity_id=str(row.id),
        before=before,
        after=after,
        correlation_id=correlation_id_var.get() or "unknown",
    )


# --- Audit log (admin, E2.8) -----------------------------------------------------------------


def list_audit(
    session: Session,
    actor: CurrentUser,
    secret: bytes,
    *,
    limit: str | None,
    cursor: str | None,
    entity_type: str | None,
    entity_id: str | None,
    actor_id: str | None,
    start: str | None,
    end: str | None,
) -> tuple[list[AuditLog], str | None]:
    """One page of the tenant's audit rows, newest first, and the next page's cursor (or None).

    `from`/`to` are ISO 8601 with a timezone, at most 92 days apart; with only one of them the
    other end is 92 days away. A bad query is 400 on the parameter (docs/api-conventions.md).
    """
    size = parse_limit(limit)
    if entity_type is not None and not ENTITY_TYPE.match(entity_type):
        raise bad_param("entity_type", "must be lowercase letters and underscores")
    for name, value in (("entity_id", entity_id), ("actor", actor_id)):
        if value is not None and not 1 <= len(value) <= 255:
            raise bad_param(name, "must be 1 to 255 characters")
    lo, hi = _instant("from", start), _instant("to", end)
    if lo and hi and lo > hi:
        raise bad_param("from", "must not be after `to`")
    if lo and hi and hi - lo > AUDIT_MAX_RANGE:
        raise bad_param("from", "the range can be at most 92 days")
    if lo and not hi:
        hi = lo + AUDIT_MAX_RANGE
    elif hi and not lo:
        lo = hi - AUDIT_MAX_RANGE
    tenant = str(actor.tenant_id)
    before_id = None
    if cursor:
        position = decode_cursor(cursor, tenant, secret)
        try:
            before_id = uuid.UUID(str(position["before"]))
        except (KeyError, ValueError):
            bad = bad_param("cursor", "invalid or expired cursor", ErrorCode.INVALID_CURSOR)
            raise bad from None
    rows = audit_repository.search(
        session,
        actor.context().tenant_id,  # the token's tenant, never a parameter
        entity_type=entity_type,
        entity_id=entity_id,
        actor_id=actor_id,
        start=lo,
        end=hi,
        before_id=before_id,
        limit=size,
    )
    if len(rows) <= size:
        return rows, None
    rows = rows[:size]
    return rows, encode_cursor({"before": str(rows[-1].id)}, tenant, secret)


def _instant(name: str, raw: str | None) -> datetime | None:
    if raw is None:
        return None
    try:
        value = datetime.fromisoformat(raw)
    except ValueError:
        raise bad_param(name, "must be an ISO 8601 date-time") from None
    if value.tzinfo is None:
        raise bad_param(name, "must include a timezone, e.g. 2026-10-15T00:00:00Z")
    return value


# --- The users mirror ------------------------------------------------------------------------


class SqlUserDirectory:
    def __init__(self, sessions: Callable[[], sessionmaker[Session]], audit: SecurityAudit) -> None:
        self.sessions = sessions
        self.audit = audit

    def sync(self, user: CurrentUser) -> frozenset[str] | None:
        if user.tenant_id is None:  # current_user only syncs tenant users
            return None
        with auth_scoped(self.sessions()) as session:  # the mirror may insert/refresh the user
            tenant = session.get(Tenant, user.tenant_id)
            if tenant is None:  # an organization SBAM doesn't know (or an orphan one)
                self._deny(user, "unknown tenant")
                raise tenant_mismatch()
            if tenant.status != TenantStatus.ACTIVE:
                raise tenant_suspended()
            row = repository.user_by_sub(session, user.keycloak_sub, user.tenant_id)
            bindings = ProvisioningRepository(
                session, user.context()
            ).invitation_creations_for_subject(user.keycloak_sub)
            if bindings and (
                len(bindings) != 1
                or bindings[0].checkpoint not in {"ACTIVE", "COMPLETE"}
                or bindings[0].deleted_at is not None
                or row is None
                or row.tenant_id != tenant.id
                or row.status != UserStatus.ACTIVE
                or row.deleted_at is not None
            ):
                self._deny(user, "provisioning membership not active")
                raise unauthenticated()
            if self._routed():
                return self._mirror_routed(session, user, tenant, row)
            created = False
            if row is None and user.via_context:  # a selected workspace never creates membership
                self._deny(user, "membership missing")
                raise unauthenticated()
            if row is None:
                created = self._insert(session, user)
                row = repository.user_by_sub(session, user.keycloak_sub, user.tenant_id)
            if row is None or row.tenant_id != tenant.id:  # never move a user between tenants
                self._deny(user, "tenant mismatch")
                raise tenant_mismatch()
            if row.status == UserStatus.DEACTIVATED:
                self._deny(user, "deactivated")
                raise unauthenticated()
            status = self._refresh(session, row, user, created)
            if (
                status != UserStatus.ACTIVE
            ):  # R2: no authority for a subject the database has not activated
                return frozenset()
            return frozenset(
                row.portal_roles
            )  # what the database grants, after this request's refresh

    def _routed(self) -> bool:
        from sbam_api.db.routing import RoutedSessions

        return isinstance(self.sessions(), RoutedSessions)

    def _mirror_routed(
        self, session: Session, user: CurrentUser, tenant: Tenant, row: User | None
    ) -> frozenset[str]:
        """Under routing the whole mirror is ONE reviewed routine (`bam_auth.mirror_login_v1`, RED
        item B): tenant from the authenticated principal, activation gated on a verified mailbox
        AND an eligible invitation/provisioning state in one conditional UPDATE, audit rows inside,
        roles returned only for an ACTIVE row. Request-path row creation is REFUSED here (R4),
        whatever `via_context` says.
        """
        if row is None:  # R4: membership rows are created by the provisioning/invitation commands
            self._deny(user, "membership missing")
            raise unauthenticated()
        if row.tenant_id != tenant.id:  # never move a user between tenants
            self._deny(user, "tenant mismatch")
            raise tenant_mismatch()
        if row.status == UserStatus.DEACTIVATED:
            self._deny(user, "deactivated")
            raise unauthenticated()
        result = session.execute(  # reviewed routine call, fixed SQL, bound parameters
            text("SELECT status, portal_roles FROM bam_auth.mirror_login_v1(:s,:e,:d,:sid,:v)"),
            {
                "s": user.keycloak_sub,
                "e": user.email,
                "d": user.display_name,
                "sid": user.session_id,
                "v": user.email_verified is True,
            },
        ).first()
        session.commit()
        if result is None:  # the row vanished between the read and the routine: nothing granted
            self._deny(user, "membership missing")
            raise unauthenticated()
        if (
            result.status != UserStatus.ACTIVE.value
        ):  # R2: an INVITED row that stayed INVITED has no roles
            return frozenset()
        return frozenset(result.portal_roles)

    def _insert(self, session: Session, user: CurrentUser) -> bool:
        """Create the row if the subject is new; True when this request created it.

        Self-registration from a token alone is a development/test-harness compatibility path ONLY:
        under routing it is refused outright (fail-closed), whatever `via_context` says (RED item
        B, R4).
        """
        if self._routed():
            self._deny(user, "membership missing")
            raise unauthenticated()
        created = repository.insert_user_if_new(
            session,
            {
                "id": user.user_id,
                "tenant_id": user.tenant_id,
                "keycloak_sub": user.keycloak_sub,
                "email": user.email,
                "display_name": user.display_name,
                "portal_roles": sorted(user.roles & set(PORTAL_ROLES)),
                "last_login_at": datetime.now(UTC),
                "last_session_id": user.session_id,
                "created_by": user.keycloak_sub,
            },
        )
        session.commit()
        if created:
            self._login(user, first=True)
        return created

    def _refresh(self, session: Session, row: User, user: CurrentUser, created: bool) -> UserStatus:
        """Mirror the token onto the row. Each change is one conditional UPDATE (#429), so parallel
        first requests of a new session all succeed and only the one whose UPDATE changed the row
        writes its audit event: one LOGIN per new session, one USER_EMAIL_CHANGED per change.

        Legacy (non-routed) twin of `bam_auth.mirror_login_v1` (RED item B): the email mirrors only
        from a VERIFIED mailbox, and `INVITED -> ACTIVE` needs a verified mailbox equal to the
        row's invited address AND a durable onboarding record (an unexpired PENDING or ACCEPTED
        invitation, or an ACTIVE/COMPLETE provisioning operation), in one conditional UPDATE; a
        PENDING invitation is spent (ACCEPTED) in the same transaction. Returns the row's status
        AFTER this request: only an ACTIVE row is granted roles."""
        old_email = row.email
        verified = user.email_verified is True
        mirrored = {"email": user.email, "display_name": user.display_name}
        if (
            not verified
        ):  # an unverified claim never rewrites the address invitations are matched against
            mirrored.pop("email")
        mirror = any(getattr(row, column) != value for column, value in mirrored.items())
        new_login = (
            not created and user.session_id is not None and user.session_id != row.last_session_id
        )
        invited = row.status == UserStatus.INVITED
        if not (mirror or new_login or invited):
            return UserStatus(
                row.status
            )  # the usual request: nothing to write, no transaction spent
        email_changed = mirror and repository.update_user_if(session, row, mirrored)
        logged_in = new_login and repository.update_user_if(
            session,
            row,
            {
                "last_session_id": user.session_id,
                "last_login_at": datetime.now(UTC),
            },
            User.last_session_id.is_distinct_from(user.session_id),
        )
        activated = False
        if (
            invited
            and verified
            and user.email
            and email_policy.activation_allowed(
                session, row.tenant_id, user.email
            )  # FINAL activation
        ):
            activated = repository.update_user_if(
                session,
                row,
                {"status": UserStatus.ACTIVE.value},
                repository.activation_eligible(
                    row.tenant_id, user.email, user.keycloak_sub, datetime.now(UTC)
                ),
            )
            if activated:  # single use: spend the invitation in the SAME transaction
                repository.consume_direct_invitation(
                    session, row.tenant_id, user.email, datetime.now(UTC)
                )
        session.commit()
        if logged_in:
            self._login(user, first=False)
        if activated:
            self.audit.event(
                actor=user.keycloak_sub,
                tenant_id=row.tenant_id,
                action="USER_ACTIVATED",
                entity="user",
                entity_id=str(row.id),
                after={"via": "first_login", "email_verified": True},
            )
        if (
            email_changed and "email" in mirrored and old_email != user.email
        ):  # old address stays in the trail
            self.audit.event(
                actor=user.keycloak_sub,
                tenant_id=row.tenant_id,
                action="USER_EMAIL_CHANGED",
                entity="user",
                entity_id=str(row.id),
                before={"email": old_email},
                after={"email": user.email},
            )
        if (
            invited and not activated
        ):  # still INVITED (or someone else activated it): ask the database
            session.refresh(row)
        return UserStatus(UserStatus.ACTIVE if activated else row.status)

    def _login(self, user: CurrentUser, *, first: bool) -> None:
        self.audit.event(
            actor=user.keycloak_sub,
            tenant_id=user.tenant_id,
            action="LOGIN",
            entity="user",
            entity_id=str(user.user_id),
            after={"first_login": first},
        )

    def _deny(self, user: CurrentUser, reason: str) -> None:
        self.audit.denied(actor=user, route="login", target=str(user.tenant_id), reason=reason)
