# ruff: noqa: E501
"""FDE decision on a held ISATVON patch (accept / reject) on the joined command.

COMMIT-FIRST IRREVERSIBLE-DECISION variant (third template, see docs/implementation/meta.yaml):
ONE joined command commits the decision (accept also rewrites the Sub-Skill content + edit log; both write the
`ISATVON_PATCH_*` audit carrying the request key), the lease and the journal in a single transaction. AFTER it,
with no lock held, the existing `retry` goes to the build workflow on the SAME key (the workflow dedupes on it).
A decision is NEVER compensated: accept changes content later builds stand on. A signal that cannot be confirmed is
settled by asking the BUILD workflow (`retry_keys`): applied => stands; otherwise the decision stays committed and
`sbam_workers.mirror.resend_orphan_decisions` re-sends on the same key (bounded), then audits
`SIGNAL_ABANDONED`. The FDE re-pressing the button re-enters idempotently (same key dedupes commit and signal).
"""

import asyncio
import uuid
from typing import Any, Literal

from sbam_contracts.build import RETRY_SIGNAL, SubSkillRetry
from sbam_contracts.held_patch import PatchDecided, PatchDecision
from sqlalchemy.orm import Session

from sbam_api.builds import patch_decision
from sbam_api.builds.service import (
    NotInReview,
    build_status,
    ensure_waiting,
    latest_build_id,
    retry_build,
)
from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.core.offload import session_scope
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.pipeline.service import TemporalUnavailable
from sbam_api.projects.joined import require_fde_active
from sbam_api.temporal.client import OrchestratorUnavailable

__all__ = ["RETRY_SIGNAL", "decide_via_runtime", "was_applied"]


async def was_applied(client: Any, sub_skill_id: uuid.UUID, key: str) -> bool | None:
    """Ask the build workflow whether it took this key. None = it cannot answer (unknown)."""
    try:
        build_id = await latest_build_id(client, sub_skill_id)
        if build_id is None:
            return None
        status = await build_status(client, build_id)
    except OrchestratorUnavailable:
        return None
    if status is None:
        return None
    return key in status.retry_keys


async def decide_via_runtime(
    runtime: JoinedCommandRuntime, sessions: Any, get_client: Any, user: CurrentUser,
    project_id: uuid.UUID, workflow_id: uuid.UUID, sub_id: uuid.UUID, key: str, body: PatchDecision,
    decision: Literal["ACCEPTED", "REJECTED"], if_match: str | None,
) -> PatchDecided:  # fmt: skip
    client = await get_client()
    tenant_id = user.context(project_id).tenant_id

    def seen_before(session: Session) -> bool:
        return patch_decision.decided(session, user, project_id, workflow_id, sub_id, key)

    async with session_scope(sessions) as look:
        seen = await asyncio.to_thread(seen_before, look)
    if not seen:
        await ensure_waiting(
            client,
            tenant_id=tenant_id,
            project_id=project_id,
            workflow_id=workflow_id,
            sub_skill_id=sub_id,
        )

        def commit(session: Session) -> None:
            require_fde_active(session, user, project_id)
            with operation_correlation(key):
                if decision == "ACCEPTED":
                    patch_decision.accept(
                        session, user, project_id, workflow_id, sub_id, if_match, key, body.reason
                    )
                else:
                    patch_decision.reject(
                        session, user, project_id, workflow_id, sub_id, key, body.reason
                    )

        await asyncio.to_thread(
            run_joined, runtime, user, commit,
            command="builds_patch_" + decision.lower(),
            payload=[str(project_id), str(workflow_id), str(sub_id), if_match, body.reason],
            key=key, role=SessionRole.FDE,
        )  # fmt: skip
    retry = SubSkillRetry(
        reason=body.reason or f"ISATVON patch {decision.lower()}",
        idempotency_key=key,
        actor_id=str(user.user_id),
    )
    try:
        accepted = await retry_build(
            client,
            tenant_id=tenant_id,
            project_id=project_id,
            workflow_id=workflow_id,
            sub_skill_id=sub_id,
            retry=retry,
        )
    except (NotInReview, OrchestratorUnavailable) as failure:
        applied = await was_applied(client, sub_id, key)
        if applied:  # the workflow took it after all: the decision stands and so does the signal
            status = await build_status(client, await latest_build_id(client, sub_id) or "")
            return PatchDecided(
                sub_skill_id=sub_id, build_no=status.build_no if status else 0, decision=decision
            )
        # not applied / unknown: NEVER rolled back; the sweep re-sends the same key, the FDE may press again.
        if isinstance(failure, OrchestratorUnavailable):
            raise TemporalUnavailable() from None
        raise
    return PatchDecided(sub_skill_id=sub_id, build_no=accepted.build_no, decision=decision)
