"""LLM cache invalidation on the joined command (ADMIN role, tenant-context lease). Not mounted by default
(`app.state.joined_commands`). The route keeps its 404 (unknown/other-tenant key) as a precise business refusal
raised inside the command's savepoint."""

import uuid

from sbam_contracts.llm_cache import LlmCacheInvalidate, LlmCacheInvalidated
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import not_found
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.llm.repository import LlmDerivativeRepository


def invalidate_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    body: LlmCacheInvalidate,
    key: str | None,
) -> LlmCacheInvalidated:
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> LlmCacheInvalidated:
        ctx = user.context()
        with operation_correlation(operation):
            count = LlmDerivativeRepository(session, ctx).invalidate(
                cache_key=body.cache_key,
                prompt_id=body.prompt_id,
                prompt_version=body.prompt_version,
            )
            if body.cache_key is not None and count == 0:
                raise not_found()
            record(
                session,
                tenant_id=user.tenant_id,
                actor_id=str(user.user_id),
                action="LLM_DERIVATIVE_INVALIDATED",
                entity_type="llm_derivative",
                entity_id=body.cache_key,
                after={
                    "cache_key": body.cache_key,
                    "prompt_id": body.prompt_id,
                    "prompt_version": body.prompt_version,
                    "invalidated": count,
                },
                correlation_id=operation,
            )
        return LlmCacheInvalidated(invalidated=count)

    return run_joined(
        runtime,
        user,
        business,
        command="llm_cache_invalidate",
        payload=body.model_dump(mode="json"),
        key=operation,
    )
