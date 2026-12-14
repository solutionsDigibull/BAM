"""Builds the two things `client.py`'s admit/release cutover needs from an ordinary LLM call:
a `DispatchRequest` (`finance_ports.py`) and a `HoldPolicy` (`finance_gateway.py`).

Not wired into `client.py` yet — see `finance_gateway.py`'s and `finance_executor.py`'s own module
docstrings for the activation gate this sits behind, and
`docs/security/finance-authority-contract.md` §10 for the two named, blocking preconditions this
slice does not resolve: no ledger/metering writer (so publish/settle stays untouched, admit-only),
and — found while building this module — no caller anywhere captures a real
`dispatch_price_bindings` row for a dispatch, which `reserve_v1` hard-requires. The price binding
`build_dispatch_request` constructs below is therefore a syntactically valid placeholder (passes
its own dataclass validation) that **will not** pass `reserve_v1`'s re-validation against a real
database until that second precondition is separately resolved — this module does not attempt to
solve that; it only builds what the gateway's own already-accepted interface needs.

`invocation_id`/`dispatch_id` are derived deterministically from
`(temporal_workflow_id, activity_id, attempt)` (Q6, agreed 2026-12-15): a fresh Temporal attempt —
the only thing that ever retries a `client.py` call — gets a fresh id, so a released admission is
never re-admitted under the same, now-unique-forever `dispatch_id`
(`reserve_v1`: "a dispatch is reserved exactly once, ever").
"""

import hashlib
import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sbam_api.llm_admission.finance_ports import DispatchRequest
from sbam_api.metering.identity import Attribution
from sbam_api.metering.pricing import DispatchPriceBinding

from sbam_workers.llm.finance_gateway import Hold, HoldPolicy
from sbam_workers.llm.store import LlmScope

_NAMESPACE = uuid.UUID("2f9b6c1a-7d4e-4a6b-9f3c-8e5a1d2b6c4f")


def _id(scope: LlmScope, label: str) -> uuid.UUID:
    return uuid.uuid5(
        _NAMESPACE, f"{scope.temporal_workflow_id}|{scope.activity_id}|{scope.attempt}|{label}"
    )


def build_dispatch_request(scope: LlmScope, alias: str, account_id: uuid.UUID) -> DispatchRequest:
    """One call's `DispatchRequest`. Deterministic in everything except `price.pricing_at` (wall
    clock, informational only — `reserve_v1` checks it against the price-version's own effective
    window, which this placeholder binding has no real counterpart for yet, see module docstring).
    """
    dispatch_id = _id(scope, "dispatch")
    request_sha256 = (
        "sha256:"
        + hashlib.sha256(
            json.dumps([alias, scope.tenant_id.hex, scope.project_id.hex], sort_keys=True).encode()
        ).hexdigest()
    )
    price_fingerprint = (
        "sha256:" + hashlib.sha256(f"placeholder-price|{alias}".encode()).hexdigest()
    )
    return DispatchRequest(
        invocation_id=_id(scope, "invocation"),
        dispatch_id=dispatch_id,
        request_sha256=request_sha256,
        mode_generation=1,
        attribution=Attribution(
            scope.tenant_id, project_id=scope.project_id, attempt_id=dispatch_id
        ),
        price=DispatchPriceBinding(
            price_version_id=_id(scope, "price-version"),
            price_fingerprint=price_fingerprint,
            financial_account_id=account_id,
            model=alias,
            pricing_at=datetime.now(UTC),
        ),
    )


def hold_policy_from_settings(currency: str, amount_usd: Decimal) -> HoldPolicy:
    """A flat hold per call, same number the legacy soft budget already reserves
    (`WorkerSettings.llm_reserve_default_usd`) — no new amount-sizing decision for this slice."""

    def policy(request: DispatchRequest) -> Hold:
        del request  # flat for every request this slice; a per-alias/estimate policy is future work
        return Hold(currency, amount_usd)

    return policy
