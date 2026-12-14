"""Platform (background) jobs without a bypass identity (M3/M4).

A "platform job" is a periodic job that looks at many tenants. Almost all are tenant-local work
done in a loop: they iterate the tenants that have a JOB binding in the trusted registry and open
ONE restricted JOB principal session per tenant. There is no cross-tenant
database identity: a tenant's session can only ever see that tenant's rows (fixed-LOGIN barrier).

* `routed`  : `for_each_tenant` yields `(tenant_id, session)` per bound tenant, closing each.
* `legacy`  : (DB routing off: tests, development) one plain session, yielded once with
              `tenant_id=None`; behaviour is unchanged.

Jobs aggregate their per-tenant results and write their evidence rows per tenant (never a NULL
tenant). A job that truly needs a global fact (the Keycloak event import) uses the reviewed platform
SQL routine in `db/platform_sql.py`, not this iterator.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager

from sqlalchemy.orm import Session, sessionmaker

from sbam_api.db.routing import RoutedSessions, worker_tenant_scope
from sbam_api.tenancy.principal_sessions import PrincipalPurpose, PrincipalUnavailableError

log = logging.getLogger("sbam_api.platform_jobs")


def for_each_tenant(
    sessions: sessionmaker[Session], reason: str
) -> Iterator[tuple[uuid.UUID | None, Session]]:
    if isinstance(sessions, RoutedSessions):
        for tenant in sessions.job_tenants():
            session = sessions.for_tenant(tenant, PrincipalPurpose.JOB)
            try:
                yield tenant, session
            finally:
                session.close()
        return
    with sessions() as session:
        yield None, session


def run_per_tenant[T](
    sessions: sessionmaker[Session],
    reason: str,
    work: Callable[[uuid.UUID | None, Session], T],
    combine: Callable[[T, T], T],
    empty: T,
) -> T:
    """Run `work` once per bound tenant and combine the results. One tenant failing (a closed
    principal, a locked row) is logged WITHOUT detail and never stops the others; the first error is
    re-raised at the end so the job is retried rather than reported successful."""
    total = empty
    first_error: BaseException | None = None
    try:
        for tenant, session in for_each_tenant(sessions, reason):
            try:
                total = combine(total, work(tenant, session))
            except Exception as exc:
                log.warning("platform job tenant failed", extra={"exc_type": type(exc).__name__})
                first_error = first_error or exc
    except Exception as exc:  # the iterator itself (listing/principal) failing
        first_error = first_error or exc
    if first_error is not None:
        raise first_error
    return total


async def run_per_tenant_scoped(
    sessions: sessionmaker[Session],
    reason: str,
    body: Callable[[], Awaitable[int]],
) -> int:
    """The async sibling of `run_per_tenant`, for a job whose per-tenant unit of work is not one
    synchronous `(tenant, session)` call but a whole async routine -- Temporal client RPCs
    interleaved with its own ambient `sessions()()` calls spread across several helper functions --
    that needs `worker_tenant_scope`'s contextvar open around all of it, not a session handed in
    once. Runs `body()` once per bound tenant with that tenant's scope open, summing the returned
    counts. One tenant failing is logged WITHOUT detail and never stops the others; the first error
    is re-raised at the end so the job is retried rather than reported successful -- the same
    contract as `run_per_tenant`, and the one `sow/approval_relay.py`'s `relay_sow_approvals` (an
    async activity with the identical ambient-session shape) already hand-rolls for itself.
    Unrouted (`db_routing=off`), runs `body()` once, unscoped."""
    if not isinstance(sessions, RoutedSessions):
        return await body()
    total = 0
    first_error: BaseException | None = None
    for tenant_id in sessions.job_tenants():
        try:
            with worker_tenant_scope(tenant_id):
                total += await body()
        except Exception as exc:
            log.warning(
                "platform job tenant failed",
                extra={"exc_type": type(exc).__name__, "reason": reason},
            )
            first_error = first_error or exc
    if first_error is not None:
        raise first_error
    return total


@contextmanager
def job_session(
    sessions: sessionmaker[Session], reason: str, tenant_id: uuid.UUID | None = None
) -> Iterator[Session]:
    """One session for tenant-local background work whose tenant is KNOWN to the caller.

    Routed: the tenant's own JOB principal (a missing tenant fails closed). Legacy: the old
    plain session."""
    if isinstance(sessions, RoutedSessions):
        if tenant_id is None:
            raise PrincipalUnavailableError("background database access needs a tenant")
        session = sessions.for_tenant(tenant_id, PrincipalPurpose.JOB)
        try:
            yield session
        finally:
            session.close()
        return
    with sessions() as session:
        yield session
