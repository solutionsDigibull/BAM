"""Activity interceptor: scope background database access to the activity's verified tenant (M3).

Temporal activity inputs are produced by the API/workflows from verified server state (the request
`tenant_id`), never from a browser field. With fixed-LOGIN routing ON the worker has no tenant-less
database access: this interceptor sets `worker_tenant_scope` from the single tenant UUID carried by
the activity input, and an activity without one gets no session (it fails closed). Platform jobs
(no tenant) must iterate tenants explicitly and open one scope per tenant.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sbam_api.db.routing import worker_tenant_scope
from temporalio.worker import ActivityInboundInterceptor, ExecuteActivityInput, Interceptor


def tenant_of(args: Any) -> uuid.UUID | None:
    """The single distinct tenant UUID among the arguments' `tenant_id` attributes, else None."""
    found = {
        value
        for arg in args
        for value in [getattr(arg, "tenant_id", None)]
        if isinstance(value, uuid.UUID)
    }
    return next(iter(found)) if len(found) == 1 else None


@contextmanager
def scoped(args: Any) -> Iterator[None]:
    tenant = tenant_of(args)
    if tenant is None:
        yield
        return
    with worker_tenant_scope(tenant):
        yield


class _Inbound(ActivityInboundInterceptor):
    async def execute_activity(self, input: ExecuteActivityInput) -> Any:
        with scoped(input.args):
            return await super().execute_activity(input)


class TenantScopeInterceptor(Interceptor):
    def intercept_activity(
        self, next: ActivityInboundInterceptor
    ) -> ActivityInboundInterceptor:
        return _Inbound(next)
