"""Row-level-security plumbing (#440 PR A): the transaction-local settings RLS policies will read.

`session.info["tenant_id"]` (set by the tenant-scoped repository, or by auth for a request) becomes
`app.tenant_id`, and `session.info["rls_bypass"]` becomes `app.rls_bypass`, both with
`set_config(..., true)`: they end with the transaction and never leak to the next user of a pooled
connection. An `after_begin` listener applies them at the start of EVERY transaction of the
session, including the one after a commit or rollback. No policy reads them yet, so behaviour is
unchanged. Only PostgreSQL has settings to set; on any other dialect (SQLite in tests) everything
here is a no-op.
"""

import logging
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Connection, event, text
from sqlalchemy.orm import Session, SessionTransaction

log = logging.getLogger("sbam_api.rls")

TENANT_KEY = "tenant_id"
BYPASS_KEY = "rls_bypass"


def apply(connection: Connection, info: Mapping[str, Any]) -> None:
    """Set the transaction-local settings the session's `info` asks for (PostgreSQL only)."""
    if connection.dialect.name != "postgresql":
        return
    if info.get(TENANT_KEY) is not None:
        connection.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(info[TENANT_KEY])}
        )
    if info.get(BYPASS_KEY):
        connection.execute(text("SELECT set_config('app.rls_bypass', 'on', true)"))


@event.listens_for(Session, "after_begin")
def _after_begin(session: Session, transaction: SessionTransaction, connection: Connection) -> None:
    apply(connection, session.info)


def apply_now(session: Session) -> None:
    """For a transaction that began before the info was set: its `after_begin` has already run."""
    if session.in_transaction():
        apply(session.connection(), session.info)


def bind_tenant(session: Session, tenant_id: uuid.UUID) -> None:
    """Put the tenant on the session (and on its open transaction): the last one wins.

    # ponytail: a session switching tenants makes an earlier repository fail closed (empty, 404),
    # because the database then shows only the new tenant; per-query re-binding if that ever bites.
    """
    if session.info.get(TENANT_KEY) == tenant_id:
        return
    session.info[TENANT_KEY] = tenant_id
    apply_now(session)


def bind_tenant_if_unset(session: Session, tenant_id: uuid.UUID | None) -> None:
    """For code that is handed a session and a tenant id (the audit repository): bind the tenant
    only when the session has none, so a request already bound to its tenant is never switched. A
    different tenant then fails closed at the database (`WITH CHECK`) instead of rebinding."""
    if tenant_id is not None and session.info.get(TENANT_KEY) is None:
        bind_tenant(session, tenant_id)


@contextmanager
def platform_scope(session: Session, reason: str) -> Iterator[None]:
    """An explicit, logged RLS bypass for a platform job that legitimately reads across tenants."""
    log.info("rls bypass on: %s", reason)
    session.info[BYPASS_KEY] = True
    apply_now(session)
    try:
        yield
    finally:
        session.info.pop(BYPASS_KEY, None)
        if session.in_transaction() and session.connection().dialect.name == "postgresql":
            session.connection().execute(text("SELECT set_config('app.rls_bypass', 'off', true)"))
        log.info("rls bypass off: %s", reason)
