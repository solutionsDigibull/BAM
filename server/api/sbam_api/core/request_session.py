"""One database session per request (audit A-12).

A request used to open three sessions before its handler did anything: the membership lookup, the
users-mirror sync and the handler's own. `RequestSessionMiddleware` gives each HTTP request a
holder; the first code that needs a session creates it from the app's sessionmaker, and everything
else in the request gets the same one. The middleware closes it when the request ends (after the
response and any cleanup), so a handler that raises still gives its connection back.

Outside a request (workers, scripts, tests that call a function directly) there is no holder, and
`request_scoped` opens and closes a session of its own, exactly as before.

A session is not thread-safe, but a request uses it one step at a time: FastAPI resolves sync
dependencies in order, each in a worker thread that sees the same holder (anyio copies the context).
"""

import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

import anyio.to_thread
from sqlalchemy.orm import Session, sessionmaker
from starlette.types import ASGIApp, Receive, Scope, Send

from sbam_api.db.tenant_guc import bind_tenant
from sbam_api.db.write_guard import WriteAuthority
from sbam_api.db.write_guard import install as install_guard
from sbam_api.tenancy.principal_sessions import PrincipalPurpose, PrincipalUnavailableError


class RequestSession:
    """The session of one request, created on first use."""

    def __init__(self) -> None:
        self._session: Session | None = None
        self._tenant_id: uuid.UUID | None = None
        self._lock = threading.Lock()
        self.purpose = PrincipalPurpose.READ
        self.guard_enabled = False  # set by the middleware for writing requests when configured
        self.authority: WriteAuthority | None = None
        self.armed = False

    def require_purpose(self, purpose: PrincipalPurpose) -> None:
        """Raise the request's database purpose (read -> command); never lowers it. A session
        already open under a weaker purpose is rolled back and closed so the next use obtains one
        on the stronger principal (objects loaded earlier are detached)."""
        with self._lock:
            if purpose is self.purpose or self.purpose is PrincipalPurpose.COMMAND:
                return
            self.purpose = purpose
            session, self._session = self._session, None
        if session is not None:
            session.rollback()
            session.close()

    def get(self, factory: sessionmaker[Session]) -> Session:
        with self._lock:
            if self._session is None:
                self._session = factory()
                if self._tenant_id is not None:
                    bind_tenant(self._session, self._tenant_id)
                if self.guard_enabled:
                    install_guard(self._session, lambda: self.authority, lambda: self.armed)
            return self._session

    def arm(self, authority: WriteAuthority) -> None:
        """The authentication phase is over: from now on a write needs this authority (M5)."""
        with self._lock:
            self.authority, self.armed = authority, True

    def set_project(self, project_id: uuid.UUID) -> None:
        with self._lock:
            if self.authority is not None:
                self.authority.project_id = project_id

    def add_exclusive(self, *kinds: str) -> None:
        with self._lock:
            if self.authority is not None:
                self.authority.exclusive = self.authority.exclusive | frozenset(kinds)

    def add_users(self, *user_ids: uuid.UUID) -> None:
        with self._lock:
            if self.authority is not None:
                self.authority.other_users = (*self.authority.other_users, *user_ids)

    def bind_tenant(self, tenant_id: uuid.UUID) -> None:
        """The verified tenant of this request (#440): on the session now, or when it is created.
        The holder is shared by reference across the threadpool, which a ContextVar set in a
        dependency's thread would not be."""
        with self._lock:
            self._tenant_id = tenant_id
            if self._session is not None:
                bind_tenant(self._session, tenant_id)

    def close(self) -> None:
        with self._lock:
            session, self._session = self._session, None
        if session is not None:
            session.close()


_current: ContextVar[RequestSession | None] = ContextVar("request_session", default=None)


def current_route() -> tuple[uuid.UUID | None, PrincipalPurpose]:
    """The verified tenant and database purpose of the current request (none outside a request)."""
    holder = _current.get()
    if holder is None:
        return None, PrincipalPurpose.COMMAND
    return holder._tenant_id, holder.purpose


def arm_request_guard(authority: WriteAuthority) -> None:
    holder = _current.get()
    if holder is not None and holder.guard_enabled:
        holder.arm(authority)


def request_guard_project(project_id: uuid.UUID) -> None:
    holder = _current.get()
    if holder is not None:
        holder.set_project(project_id)


def request_guard_exclusive(*kinds: str) -> None:
    """Declare rows the write will itself change (tenant, actor, project, users): locked FOR NO KEY
    UPDATE in protocol order instead of FOR SHARE (no lock upgrade, no deadlock)."""
    holder = _current.get()
    if holder is not None:
        holder.add_exclusive(*kinds)


def request_guard_users(*user_ids: uuid.UUID) -> None:
    """Declare the other users a write will touch (locked in sorted order, R5)."""
    holder = _current.get()
    if holder is not None:
        holder.add_users(*user_ids)


def require_request_purpose(purpose: PrincipalPurpose) -> None:
    """For code that must write during a safe-method request (the users mirror on first sight)."""
    holder = _current.get()
    if holder is not None:
        holder.require_purpose(purpose)


def bind_request_tenant(tenant_id: uuid.UUID) -> None:
    """Call after the token is verified. Outside a request there is no holder: nothing to do."""
    holder = _current.get()
    if holder is not None:
        holder.bind_tenant(tenant_id)


@contextmanager
def request_scoped(factory: sessionmaker[Session], *, settle: bool = True) -> Iterator[Session]:
    """The request's session (or a private one outside a request).

    `settle=True` (the auth path) ends any transaction the block left open when it exits, so the
    next user of the shared session starts clean: a handler that uses `with session.begin()` must
    not find a read transaction from the membership lookup still open. The handler's own use
    (`settle=False`) leaves the transaction to the handler and to the end of the request.
    """
    holder = _current.get()
    if holder is None:
        with factory() as session:
            yield session
        return
    session = holder.get(factory)
    try:
        yield session
    finally:
        if settle and session.in_transaction():
            session.rollback()


@contextmanager
def auth_scoped(factory: sessionmaker[Session]) -> Iterator[Session]:
    """The authentication phase of a request (user mirror, session lease, grants).

    It must write (first-sight mirror, session enrollment/activity), so under routing it runs on
    the tenant's COMMAND principal in its OWN short session, leaving the handler's session on the
    route's own purpose (a GET stays on the READ principal). Without routing: the request session.
    """
    from sbam_api.db.routing import RoutedSessions

    if not isinstance(factory, RoutedSessions):
        with request_scoped(factory) as session:
            yield session
        return
    tenant, _ = current_route()
    if tenant is None:
        raise PrincipalUnavailableError("authentication needs a verified tenant")
    session = factory.for_tenant(tenant, PrincipalPurpose.COMMAND)
    try:
        yield session
    finally:
        session.close()


@contextmanager
def private_scoped(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Private actor stores (threads, notifications, connections) under fixed-LOGIN routing.

    The PRIVATE principal is a different database identity from the request's domain principal, so
    it never shares the request session: it gets its own session, closed (and its socket returned)
    when the block ends. Without routing this is exactly the request's own session.
    """
    from sbam_api.db.routing import RoutedSessions

    if not isinstance(factory, RoutedSessions):
        with request_scoped(factory, settle=False) as session:
            yield session
        return
    tenant, _ = current_route()
    if tenant is None:
        raise PrincipalUnavailableError("private database access requires a verified tenant")
    session = factory.for_tenant(tenant, PrincipalPurpose.PRIVATE)
    try:
        yield session
    finally:
        session.close()


def _guard_on(app: object) -> bool:
    settings = getattr(getattr(app, "state", None), "settings", None)
    if settings is None:
        return False
    mode = getattr(settings, "write_guard", "off")
    if mode == "auto":
        from sbam_api.core.settings import deployed_env

        return deployed_env(settings.sbam_env) or getattr(settings, "db_routing", "off") != "off"
    return mode == "on"


class RequestSessionMiddleware:
    """Pure ASGI: opens the request's holder and closes its session when the request is over."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        holder = RequestSession()
        if scope.get("method", "GET") not in {"GET", "HEAD", "OPTIONS"}:
            holder.purpose = PrincipalPurpose.COMMAND  # safe methods read; others may write
            holder.guard_enabled = bool(scope.get("app") and _guard_on(scope["app"]))
        token = _current.set(holder)
        try:
            await self.app(scope, receive, send)
        finally:
            _current.reset(token)
            await anyio.to_thread.run_sync(holder.close)
