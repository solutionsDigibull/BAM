"""Safety half of the SIGNAL template (commit first, signal outside the lock, sweep re-sends, bounded,
compensate).

A committed-but-unsignalled command may only be compensated when the WORKFLOW itself says the
signal had no effect. `settle()` asks it: query the outcome of the signal's idempotency key; if
still `unseen`, send `withdraw_signal` (handled in order by the workflow's single thread, so the
fate is fixed from then on) and query again. `applied` => never compensate (the build runs, the
command stands). `withdrawn`/`ignored`/closed-and-unseen => compensate. Unreachable Temporal =>
unknown: leave it to the next sweep round."""

import enum
import uuid

from sbam_contracts.runs import pipeline_workflow_id
from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode

from sbam_api.temporal.client import RPC_TIMEOUT


class Fate(enum.Enum):
    APPLIED = "applied"
    NOT_APPLIED = (
        "not_applied"  # withdrawn / ignored / the workflow is gone: nothing will ever apply it
    )
    UNKNOWN = "unknown"  # Temporal unreachable


async def _outcome(handle, key: str) -> str | None:  # type: ignore[no-untyped-def]
    try:
        return str(await handle.query("signal_outcome", key, rpc_timeout=RPC_TIMEOUT))
    except RPCError as exc:
        if exc.status == RPCStatusCode.NOT_FOUND:
            return "gone"
        return None


async def settle(client: Client, project_id: uuid.UUID, key: str) -> Fate:
    handle = client.get_workflow_handle(pipeline_workflow_id(project_id))
    outcome = await _outcome(handle, key)
    if outcome is None:
        return Fate.UNKNOWN
    if outcome == "unseen":
        try:
            await handle.signal("withdraw_signal", key, rpc_timeout=RPC_TIMEOUT)
        except RPCError as exc:
            if exc.status != RPCStatusCode.NOT_FOUND:
                return Fate.UNKNOWN
            return Fate.NOT_APPLIED  # closed: a signal for it can never arrive
        outcome = await _outcome(handle, key)
        if outcome is None:
            return Fate.UNKNOWN
    if outcome == "applied":
        return Fate.APPLIED
    return Fate.NOT_APPLIED  # withdrawn | ignored | gone
