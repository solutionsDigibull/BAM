"""Browser-session-scoped portal contexts (#1559 first slice): pure decisions only.

Epic #1559 (independent, suspendable Admin/FDE portal contexts per browser session) is mostly
already covered by the existing central-authority session model (`session_policy.py`,
`session_transactions.py`, ADR 0053/0054): per-role inactivity/absolute limits, activity
classification and a `Lease` that already refuses to be "resurrected" by activity after expiry.
The genuine gap (see the #1559 investigation comment) is that today one browser session holds
AT MOST ONE authenticated identity (one Auth.js cookie, one `CustomerSessionLease`): there is no
layer above that can hold two independent, simultaneously-suspendable portal identities.

This module is that layer, reusing `Lease`/`Binding`/`evaluate`/`replacement_is_fresh` UNCHANGED:
a portal context literally IS a `Lease` (it already carries `authenticated_at`, `last_activity_at`,
`limits`, `revoked`, `step_up_at`), so "two independent portal contexts" means keeping more than
one `Lease` per browser session, not reinventing expiry semantics.

Not included here (left for the adapter / a follow-on PR, same split `session_transactions.py`
already uses for the single-portal case):
- persistence, DB locking and cross-request atomicity (a `Transaction`-style port, see
  `session_transactions.Coordinator`);
- concurrent-switch serialization (a row lock per browser session);
- Keycloak backchannel revocation and the "sign out everywhere" tier (needs the IdP, not just
  local state);
- the browser-session-identifier cookie itself and Auth.js/API wiring.

No route, store or middleware is registered here, and nothing here is reachable from a request.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType

from sbam_api.identity.session_policy import (
    Activity,
    Binding,
    Decision,
    Lease,
    Limits,
    SessionRole,
    defaults,
    evaluate,
    replacement_is_fresh,
)


class Portal(StrEnum):
    ADMIN = "admin"
    FDE = "fde"


# Super Admin is deliberately NOT a Portal: §2 of #1559 requires it never be suspended or silently
# reactivated, and always require fresh MFA. Excluding it from this type makes that a structural
# guarantee rather than a runtime check: this module cannot represent a suspendable operator
# context. Operator sessions keep using the existing single-session operator authority unchanged.
PORTAL_ROLE: Mapping[Portal, SessionRole] = MappingProxyType(
    {Portal.ADMIN: SessionRole.ADMIN, Portal.FDE: SessionRole.FDE}
)


def limits_for_portal(portal: Portal) -> Limits:
    return defaults(PORTAL_ROLE[portal])


class SwitchDenial(StrEnum):
    SAME_PORTAL = "already_active"
    REAUTH_REQUIRED = "reauth_required"


@dataclass(frozen=True)
class PortalContextState:
    """One portal's lease, plus whether it is this browser session's active context."""

    lease: Lease
    active: bool


@dataclass(frozen=True)
class BrowserSession:
    """Every portal context open in one browser session. At most one may be active (§1)."""

    browser_session_id: str
    contexts: Mapping[Portal, PortalContextState]

    def __post_init__(self) -> None:
        if not isinstance(self.browser_session_id, str) or not self.browser_session_id.strip():
            raise ValueError("browser session requires an identifier")
        object.__setattr__(self, "contexts", MappingProxyType(dict(self.contexts)))
        if sum(1 for state in self.contexts.values() if state.active) > 1:
            raise ValueError("at most one portal context may be active")
        for portal, state in self.contexts.items():
            if portal not in PORTAL_ROLE:
                raise ValueError("unknown portal")
            if state.lease.binding.tenant_id is None:
                raise ValueError("a portal context is always tenant-bound")

    @property
    def active_portal(self) -> Portal | None:
        for portal, state in self.contexts.items():
            if state.active:
                return portal
        return None


@dataclass(frozen=True)
class SwitchResult:
    session: BrowserSession
    decision: Decision | None  # unset only when `denial` rejected the switch with no lease touched
    denial: SwitchDenial | None
    reauthenticated: bool  # True when a fresh ceremony's lease replaced the destination's context


def _with_context(
    session: BrowserSession, portal: Portal, state: PortalContextState
) -> BrowserSession:
    contexts = dict(session.contexts)
    contexts[portal] = state
    return BrowserSession(session.browser_session_id, contexts)


def _suspend_active(session: BrowserSession) -> BrowserSession:
    active = session.active_portal
    if active is None:
        return session
    return _with_context(session, active, replace(session.contexts[active], active=False))


def _mark_revoked(session: BrowserSession, portal: Portal, decision: Decision) -> BrowserSession:
    state = session.contexts[portal]
    terminal = replace(state.lease, limits=decision.effective_limits, revoked=True)
    return _with_context(session, portal, PortalContextState(terminal, False))


def admit(
    session: BrowserSession,
    portal: Portal,
    *,
    current_binding: Binding,
    current_limits: tuple[Limits, ...],
    now: datetime,
    activity: Activity = Activity.BACKGROUND,
) -> tuple[BrowserSession, Decision]:
    """Evaluate `portal`'s own lease against ITS OWN current grants (§2 "activity in one context
    never touches another"). Reusing `session_policy.evaluate` unchanged gives this for free:
    activity classification, idle/absolute arithmetic and "expired is never resurrected". The
    caller classifies `activity` exactly as the single-portal path already does
    (`session_gate.classify`): polling/refresh/heartbeats stay `Activity.BACKGROUND`.

    Raises if `portal` is not this session's active context: a suspended/unknown context is a
    401 with no side effects, decided by the caller BEFORE calling this (never silently admitted
    here) — see §1 "only the active context may authorize".
    """
    if portal not in session.contexts:
        raise KeyError("no context for this portal in this browser session")
    if session.active_portal != portal:
        raise PermissionError("portal context is not active")
    state = session.contexts[portal]
    decision = evaluate(
        state.lease,
        current_binding=current_binding,
        current_limits=current_limits,
        now=now,
        activity=activity,
    )
    if decision.denial is not None:
        return _mark_revoked(session, portal, decision), decision
    if decision.activity_at is None:
        return session, decision
    touched = replace(state.lease, last_activity_at=decision.activity_at)
    return _with_context(session, portal, replace(state, lease=touched)), decision


def switch(
    session: BrowserSession,
    destination: Portal,
    *,
    current_binding: Binding,
    current_limits: tuple[Limits, ...],
    now: datetime,
    fresh_candidate: Lease | None = None,
    challenge_started_at: datetime | None = None,
) -> SwitchResult:
    """Atomic (as a pure value transition — an adapter still owns the DB transaction and the
    per-browser-session serialization) switch per §3: validate the destination against CURRENT
    state; a still-valid suspended context reactivates silently; a missing/invalid one needs a
    verified fresh destination ceremony, passed in as `fresh_candidate` (the caller performs and
    verifies the Keycloak `prompt=login`/MFA ceremony; this function only checks timing/binding
    via `replacement_is_fresh`, exactly like the single-portal case already does).

    Reactivation never updates `last_activity_at` (§2: "prevents rapid switching from keeping a
    session alive") — only a later genuine `admit` call does. A failed/missing-ceremony switch
    leaves `session` untouched, so the caller's original active context stays active (§3 failure
    case), to be re-evaluated by `admit` on its own terms.
    """
    if session.active_portal == destination:
        return SwitchResult(session, None, SwitchDenial.SAME_PORTAL, False)
    existing = session.contexts.get(destination)
    if existing is not None and not existing.active:
        decision = evaluate(
            existing.lease,
            current_binding=current_binding,
            current_limits=current_limits,
            now=now,
        )
        if decision.denial is None:
            reactivated = _with_context(
                _suspend_active(session), destination, replace(existing, active=True)
            )
            return SwitchResult(reactivated, decision, None, False)
    if fresh_candidate is None:
        return SwitchResult(session, None, SwitchDenial.REAUTH_REQUIRED, False)
    if existing is not None:
        if challenge_started_at is None or not replacement_is_fresh(
            existing.lease, fresh_candidate, challenge_started_at=challenge_started_at, now=now
        ):
            return SwitchResult(session, None, SwitchDenial.REAUTH_REQUIRED, False)
    replaced = _with_context(
        _suspend_active(session), destination, PortalContextState(fresh_candidate, True)
    )
    return SwitchResult(replaced, None, None, True)


def sign_out(session: BrowserSession, portal: Portal) -> BrowserSession:
    """§5 tier 1 ("Sign out"): revoke exactly this portal's context, active or suspended."""
    state = session.contexts.get(portal)
    if state is None:
        return session
    return _with_context(
        session, portal, PortalContextState(replace(state.lease, revoked=True), False)
    )


def sign_out_all(session: BrowserSession) -> BrowserSession:
    """§5 tier 2 ("Sign out of all accounts in this browser"): revoke every context this browser
    session holds, active or suspended. Tier 3 ("Sign out everywhere") additionally needs Keycloak
    backchannel/admin-event revocation across devices, which is outside a pure local-state module;
    left for the adapter that already owns `revoke_all`/`SessionRevocations` (`core/auth.py`).
    """
    contexts = {
        portal: PortalContextState(replace(state.lease, revoked=True), False)
        for portal, state in session.contexts.items()
    }
    return replace(session, contexts=contexts)
