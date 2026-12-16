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

This module itself models WHICH identifier is current (`browser_session_id`, rotating on every
successful `switch()` per §3.6) and WHICH family it belongs to (`family_id`, stable) — see
`portal_context_store.py` for the port (and an in-memory reference adapter) that actually
persists a `BrowserSession`, serializes concurrent switches per family, and makes a pre-rotation
identifier stop resolving.

Still not included here or in the store (left for a follow-on PR):
- a real (Postgres) adapter and its migration — the store module below is a Protocol plus an
  in-memory reference implementation only;
- Keycloak backchannel revocation and the "sign out everywhere" tier (needs the IdP, not just
  local state);
- the HttpOnly cookie itself and Auth.js/API wiring.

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
    """Every portal context open in one browser session. At most one may be active (§1).

    `browser_session_id` is the opaque value an adapter would put in the HttpOnly cookie: §3.6
    requires it to ROTATE on every successful switch, so a pre-rotation (stale) copy stops
    authorizing immediately (acceptance test #8). `family_id` is the adapter's stable lookup/lock
    key underneath that rotating value — it never changes for the life of the browser session,
    exactly mirroring `session_models.py`'s existing `family_id`/`family_generation` split for the
    single-portal case. Omit it to default to `browser_session_id` (a session that hasn't rotated
    yet is its own family).
    """

    browser_session_id: str
    contexts: Mapping[Portal, PortalContextState]
    family_id: str = (
        ""  # "": defaults to `browser_session_id` (a never-rotated session is its own family)
    )

    def __post_init__(self) -> None:
        if not isinstance(self.browser_session_id, str) or not self.browser_session_id.strip():
            raise ValueError("browser session requires an identifier")
        if not self.family_id:
            object.__setattr__(self, "family_id", self.browser_session_id)
        elif not isinstance(self.family_id, str) or not self.family_id.strip():
            raise ValueError("browser session family requires an identifier")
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
    return BrowserSession(session.browser_session_id, contexts, family_id=session.family_id)


def _rotated(session: BrowserSession, new_browser_session_id: str) -> BrowserSession:
    """§3.6: a new opaque identifier for the SAME family; the old one must stop resolving at the
    adapter (see `portal_context_store.py`'s `replace`) — this function only produces the new
    value object, it does not know about any store."""
    return BrowserSession(new_browser_session_id, session.contexts, family_id=session.family_id)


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
    rotate_to: str | None = None,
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

    `rotate_to` (§3.6): a fresh opaque identifier the caller already generated, applied ONLY to a
    switch that actually succeeds (a failed switch rotates nothing — there is nothing new to
    invalidate the old cookie in favor of). The adapter is responsible for making the OLD
    identifier stop resolving once this is persisted (see `portal_context_store.py`).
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
            if rotate_to is not None:
                reactivated = _rotated(reactivated, rotate_to)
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
    if rotate_to is not None:
        replaced = _rotated(replaced, rotate_to)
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
