"""Ordered authority locks for tenant writes (M5), shared by all writers.

One protocol, one order, for every request that writes (`TARGET-LOCK-PROTOCOL`, local form):

  R2 tenant  ->  R3 project  ->  R4 user/grants (actor, project membership, other users by id)
  ->  R5 session lease  ->  domain rows  ->  audit/outbox  ->  COMMIT

This is the approved TARGET-LOCK-PROTOCOL order: Tenant, Project, User/grants, admission/lease.
R0/R1 (issuer/principal/family, financial) belong to the central authority and are not taken here.

R2..R5 are taken `FOR SHARE` (or `FOR NO KEY UPDATE` for rows the writer itself changes, declared
up front: a SHARE->UPDATE upgrade deadlocks), so concurrent writers do not serialize against
each other, but any authority change (revoke, logout-all, deactivate, role/membership change,
tenant suspension: all `UPDATE`s of those rows) queues behind in-flight writers and is
linearized strictly before or after them: a write is authorized by authority that is *still
held to the commit*, never by a historical ALLOW.

The guard is acquired lazily, immediately before a session's first INSERT/UPDATE/DELETE, and every
guarded fact is re-read UNDER the lock (stale reads cannot authorize). A request session flagged
`guard_required` that tries to write without an authority is refused, so a raw critical DML path
cannot bypass the protocol. Locks are held only for the (short, SQL-only) request transaction;
callers publish external effects through outboxes after the commit.
"""

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sbam_contracts.api import ErrorCode
from sqlalchemy import Connection, event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from sbam_api.core.conventions import ApiError

PORTAL_ROLES = frozenset({"sbam-fde", "sbam-admin", "super-admin"})
INFO_KEY = "write_guard"
_ACQUIRING = "write_guard_acquiring"


@dataclass
class WriteAuthority:
    tenant_id: uuid.UUID
    user_id: uuid.UUID
    roles: frozenset[str]
    sid: str | None = None
    issuer: str | None = None  # None: session enforcement is off (no lease to hold)
    subject: str | None = None  # the verified Keycloak subject (the central authority's key)
    project_id: uuid.UUID | None = None
    other_users: tuple[uuid.UUID, ...] = ()
    # Rows this writer will itself UPDATE/DELETE: taken FOR NO KEY UPDATE from the start (a SHARE
    # lock upgraded to a write lock deadlocks two such writers), so intent is declared up front.
    exclusive: frozenset[str] = frozenset()  # subset of {tenant, actor, project, users}
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    acquired: bool = False
    held_exclusive: frozenset[str] = frozenset()
    acquired_at: datetime | None = None


def _expired() -> ApiError:
    return ApiError(
        401,
        ErrorCode.UNAUTHENTICATED,
        "Session expired",
        "Your session has ended. Sign in again.",
        headers={"WWW-Authenticate": 'Bearer error="invalid_token"', "X-Session-State": "expired"},
    )


def _forbidden(detail: str) -> ApiError:
    return ApiError(403, ErrorCode.FORBIDDEN, "Not permitted", detail)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def acquire(session: Session, authority: WriteAuthority) -> None:
    """Take R0..R5 in order and verify them under the locks. Raises 401/403; nothing is written."""
    if authority.acquired:
        return
    session.info[_ACQUIRING] = True
    try:
        _acquire(session, authority)
    finally:
        session.info.pop(_ACQUIRING, None)


def _acquire(session: Session, authority: WriteAuthority) -> None:
    from sbam_api.identity.repositories import central_authority as central

    conn = session.connection()
    t, u = authority.tenant_id, authority.user_id
    if authority.issuer is not None and authority.subject is not None:
        # C0: on a pool-managed restricted LOGIN (DB_ROUTING on), prove the CURRENT
        # credential/binding
        # (login/oid/tenant/generation/purpose, under the registry SHARE guard) once on this exact
        # root, BEFORE any R0 hold. A direct-sessionmaker session (tests, routing off) carries no
        # fixed binding and skips C0. _acquire runs once per authority, so the receipt
        # is taken once.
        from sbam_api.tenancy.principal_sessions import PrincipalPurpose

        binding = session.info.get("fixed_principal_binding")
        if binding is not None and getattr(binding, "purpose", None) is PrincipalPurpose.COMMAND:
            from sbam_api.tenancy.credential_receipt import acquire_credential_receipt

            acquire_credential_receipt(session, binding)
        # R0/R1: issuer, principal, session family, FOR SHARE to COMMIT (central authority).
        _central(
            conn,
            central.hold_central,
            issuer=authority.issuer,
            subject=authority.subject,
            sid=authority.sid or "",
        )

    def mode(kind: str) -> str:
        return "FOR NO KEY UPDATE" if kind in authority.exclusive else "FOR SHARE"

    status = conn.execute(  # R2: tenant (approved order: Tenant -> Project -> User/grants -> lease)
        text(f"SELECT status FROM sbam.tenants WHERE id=:t {mode('tenant')}"),
        {"t": t},
    ).scalar_one_or_none()
    if status != "ACTIVE":
        raise _forbidden("The tenant is not active.")
    if authority.project_id is not None:  # R3: project, current state re-read under the lock
        project = conn.execute(
            text(
                "SELECT status,deleted_at FROM sbam.projects WHERE tenant_id=:t AND id=:p "
                + mode("project")
            ),
            {"t": t, "p": authority.project_id},
        ).one_or_none()
        if project is None or project[1] is not None or project[0] != "ACTIVE":
            raise _forbidden("The project is not available for changes.")
    # R4: ONE statement over the union of the acting user and every affected user, in id order, each
    # row at its strongest declared mode. Locking the actor first and the others after would let
    # two admins editing each other take SHARE(A)->UPDATE(B) against SHARE(B)->UPDATE(A).
    others = set(authority.other_users) - {u}
    strong = {x for x in (others if "users" in authority.exclusive else set())}
    if "actor" in authority.exclusive:
        strong.add(u)
    ordered = sorted({u} | others, key=str)
    rows: dict[uuid.UUID, tuple[str, list[str] | None, object]] = {}
    for uid in ordered:  # in global id order; a row's mode is fixed before any later row is locked
        found_row = conn.execute(
            text(
                "SELECT status,portal_roles,deleted_at FROM sbam.users "
                "WHERE tenant_id=:t AND id=:x "
                + ("FOR NO KEY UPDATE" if uid in strong else "FOR SHARE")
            ),
            {"t": t, "x": uid},
        ).one_or_none()
        if found_row is not None:
            rows[uid] = (found_row[0], found_row[1], found_row[2])
    actor = rows.get(u)
    if actor is None or actor[0] != "ACTIVE" or actor[2] is not None:
        raise _expired()
    granted = set(actor[1] or [])
    if (authority.roles & PORTAL_ROLES) - granted:
        raise _forbidden("A role of this session is no longer granted.")
    if authority.project_id is not None and not authority.roles & {"sbam-admin", "super-admin"}:
        member = conn.execute(
            text(
                "SELECT 1 FROM sbam.project_members WHERE tenant_id=:t AND project_id=:p "
                "AND user_id=:u AND deleted_at IS NULL FOR SHARE"
            ),
            {"t": t, "p": authority.project_id, "u": u},
        ).first()
        if member is None:
            raise _forbidden("The project assignment was removed.")
    if (
        authority.issuer is not None and authority.subject is not None
    ):  # R5: binding/admission/lease
        _central(
            conn,
            central.hold_lease,
            issuer=authority.issuer,
            subject=authority.subject,
            sid=authority.sid or "",
            user_id=u,
        )
    authority.acquired, authority.acquired_at = True, authority.clock()
    authority.held_exclusive = authority.exclusive


def recheck_before_commit(session: Session) -> None:
    """Late expiry: authority held by locks cannot be revoked, but TIME passes. Called by the
    request just before commit; an expired session rolls back instead of committing."""
    authority = session.info.get(INFO_KEY)
    if not isinstance(authority, WriteAuthority) or not authority.acquired:
        return
    if authority.issuer is None or authority.subject is None:
        return
    from sbam_api.identity.repositories import central_authority as central

    # Late expiry: the lease is re-judged by the database under the locks already held, with the
    # clock read after the statement returns; an expired or revoked session rolls back.
    _central(
        session.connection(),
        central.hold_lease,
        issuer=authority.issuer,
        subject=authority.subject,
        sid=authority.sid or "",
        user_id=authority.user_id,
    )


def _central(conn: Connection, call: Callable[..., None], **kw: object) -> None:
    from sbam_api.identity.repositories import central_authority as central

    """Run one central-authority hold on the writing connection; SBAUT = expired session (401)."""
    try:
        call(conn, **kw)
    except DBAPIError as exc:
        if central.refused(exc):
            raise _expired() from None
        raise


_DML = re.compile(
    r"^\s*(?:INSERT\b|UPDATE\b|DELETE\b|TRUNCATE\b|COPY\b|MERGE\b)"
    r"|^\s*WITH\b.*\b(?:INSERT\s+INTO|UPDATE\s+\S+\s+SET|DELETE\s+FROM)\b",
    re.IGNORECASE | re.DOTALL,
)


class ProtocolViolationError(RuntimeError):
    """A writer locked or changed a guarded row it did not declare (a programming error)."""

    def __init__(self, kinds: list[str]) -> None:
        super().__init__(
            "authority row changed without declaring it first (request_guard_exclusive): "
            + ", ".join(kinds)
        )


_LOCKING = re.compile(r"\bFOR\s+(?:NO\s+KEY\s+)?UPDATE\b", re.IGNORECASE)
_TARGET = re.compile(
    r"\b(?:FROM|UPDATE|JOIN)\s+(?:sbam\.)?\"?(tenants|projects)\"?(?=[\s,)]|$)", re.IGNORECASE
)
_WRITE_TARGET = re.compile(
    r"^\s*(?:UPDATE|DELETE\s+FROM)\s+(?:sbam\.)?\"?(tenants|projects)\"?(?=[\s,)]|$)",
    re.IGNORECASE,
)


def _exclusive_kinds(statement: str) -> frozenset[str]:
    """Guard rows (tenant/project) this statement will lock for update or change."""
    statement = _normalize(statement)
    names: set[str] = set()
    if _LOCKING.search(statement):
        names |= {m.lower() for m in _TARGET.findall(statement)}
    write = _WRITE_TARGET.match(statement)
    if write:
        names.add(write.group(1).lower())
    return frozenset({"tenant" if n == "tenants" else "project" for n in names})


_COMMENTS = re.compile(r"/\*.*?\*/|--[^\n]*", re.DOTALL)


def _normalize(statement: str) -> str:
    """Drop SQL comments (block and line) and leading whitespace/parentheses before classifying."""
    return _COMMENTS.sub(" ", statement).lstrip(" \t\r\n(")


def is_dml(statement: str) -> bool:
    """INSERT/UPDATE/DELETE/TRUNCATE/COPY/MERGE, also inside a CTE. `SELECT ... FOR UPDATE/SHARE`
    (the guard's own locks) is not a write."""
    return bool(_DML.match(_normalize(statement)))


def install(
    session: Session,
    authority_for: Callable[[], WriteAuthority | None],
    armed: Callable[[], bool],
) -> None:
    """Make `session` refuse ANY write without an acquired authority (and acquire it first).

    The check sits at the cursor, so ORM flushes, core constructs and raw SQL are all covered: there
    is no DML spelling that skips the guard. `armed` is False during the authentication phase (the
    user mirror and session lease are written by the authentication itself); once armed,
    `authority_for` must return the request's authority or the write is refused."""

    def guard() -> None:
        if not armed():
            return
        authority = authority_for()
        if authority is None:
            raise _forbidden("No authenticated tenant authority for this write.")
        session.info[INFO_KEY] = authority
        acquire(session, authority)

    def cursor(conn: object, cur: object, statement: str, *rest: object) -> None:
        if session.info.get(_ACQUIRING):
            return  # the guard's own lock statements (set only inside acquire, on this session)
        if not armed():
            return
        dml = is_dml(statement)
        kinds = _exclusive_kinds(statement)
        if not dml and not kinds:
            return
        authority = authority_for()
        if authority is not None and kinds:
            if authority.acquired and kinds - authority.held_exclusive:
                # A SHARE guard cannot be upgraded without risking a deadlock with another writer.
                raise ProtocolViolationError(sorted(kinds - authority.held_exclusive))
            authority.exclusive = authority.exclusive | kinds
        guard()

    @event.listens_for(session, "after_begin")
    def _begin(sess: Session, transaction: object, connection: Connection) -> None:
        if not event.contains(connection, "before_cursor_execute", cursor):
            event.listen(connection, "before_cursor_execute", cursor)

    @event.listens_for(session, "before_commit")
    def _commit(sess: Session) -> None:
        if armed():
            # Flush FIRST (flush, triggers and their lock waits can take time), then judge the
            # deadline. The remaining window is the COMMIT statement itself; it is not claimed away.
            sess.flush()
            recheck_before_commit(sess)

    @event.listens_for(session, "after_transaction_end")
    def _end(sess: Session, transaction: object) -> None:
        authority = sess.info.get(INFO_KEY)
        if isinstance(authority, WriteAuthority) and not sess.in_transaction():
            authority.acquired = False  # locks ended with the transaction: re-take for the next
