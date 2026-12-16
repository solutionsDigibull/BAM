"""#1559 (first slice): independent, suspendable Admin/FDE portal contexts per browser session."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sbam_api.identity.portal_contexts import (
    BrowserSession,
    Portal,
    PortalContextState,
    SwitchDenial,
    admit,
    limits_for_portal,
    sign_out,
    sign_out_all,
    switch,
)
from sbam_api.identity.session_policy import Activity, Binding, Lease, SessionRole, defaults

START = datetime(2026, 12, 16, tzinfo=UTC)


def binding(portal: Portal, *, sid: str = "sid", lease_id: str = "lease") -> Binding:
    client = "sbam-admin" if portal is Portal.ADMIN else "sbam-fde"
    return Binding(
        "https://idp.example/realms/bullm", "subject", sid, lease_id, client, "tenant", 1
    )


def lease(portal: Portal, *, at: datetime = START, lease_id: str = "lease") -> Lease:
    return Lease(
        binding(portal, lease_id=lease_id),
        created_at=at,
        authenticated_at=at,
        last_activity_at=at,
        limits=limits_for_portal(portal),
    )


def one_context(portal: Portal, *, active: bool = True, at: datetime = START) -> BrowserSession:
    return BrowserSession(
        "browser-session-1", {portal: PortalContextState(lease(portal, at=at), active)}
    )


def test_1559_t01_switch_reactivates_valid_destination_without_reauth() -> None:
    admin_lease = lease(Portal.ADMIN)
    fde_lease = lease(Portal.FDE, at=START - timedelta(minutes=5))
    session = BrowserSession(
        "b1",
        {
            Portal.ADMIN: PortalContextState(admin_lease, True),
            Portal.FDE: PortalContextState(fde_lease, False),
        },
    )
    result = switch(
        session,
        Portal.FDE,
        current_binding=fde_lease.binding,
        current_limits=(fde_lease.limits,),
        now=START,
    )
    assert result.denial is None
    assert not result.reauthenticated
    assert result.session.active_portal == Portal.FDE
    # Reactivation alone never touches last_activity_at (§2).
    assert result.session.contexts[Portal.FDE].lease.last_activity_at == fde_lease.last_activity_at
    assert result.session.contexts[Portal.ADMIN].active is False


def test_1559_t02_switch_just_after_inactivity_limit_requires_reauth() -> None:
    admin_limits = limits_for_portal(Portal.ADMIN)
    stale = lease(Portal.ADMIN, at=START - admin_limits.idle - timedelta(seconds=1))
    session = BrowserSession(
        "b1",
        {
            Portal.FDE: PortalContextState(lease(Portal.FDE), True),
            Portal.ADMIN: PortalContextState(stale, False),
        },
    )
    result = switch(
        session,
        Portal.ADMIN,
        current_binding=stale.binding,
        current_limits=(admin_limits,),
        now=START,
    )
    assert result.denial == SwitchDenial.REAUTH_REQUIRED
    assert result.session == session  # failed switch: original state stays untouched


def test_1559_t03_absolute_expiry_forces_reauth_despite_recent_activity() -> None:
    limits = limits_for_portal(Portal.FDE)
    old = lease(Portal.FDE, at=START - limits.absolute - timedelta(minutes=1))
    old = replace(old, last_activity_at=START - timedelta(seconds=1))
    session = BrowserSession(
        "b1",
        {
            Portal.ADMIN: PortalContextState(lease(Portal.ADMIN), True),
            Portal.FDE: PortalContextState(old, False),
        },
    )
    result = switch(
        session, Portal.FDE, current_binding=old.binding, current_limits=(limits,), now=START
    )
    assert result.denial == SwitchDenial.REAUTH_REQUIRED


def test_1559_t04_activity_in_one_context_never_touches_another() -> None:
    session = BrowserSession(
        "b1",
        {
            Portal.ADMIN: PortalContextState(lease(Portal.ADMIN), True),
            Portal.FDE: PortalContextState(lease(Portal.FDE), False),
        },
    )
    later = START + timedelta(minutes=5)
    updated, decision = admit(
        session,
        Portal.ADMIN,
        current_binding=session.contexts[Portal.ADMIN].lease.binding,
        current_limits=(limits_for_portal(Portal.ADMIN),),
        now=later,
        activity=Activity.HUMAN_COMMAND,
    )
    assert decision.denial is None
    assert updated.contexts[Portal.ADMIN].lease.last_activity_at == later
    assert updated.contexts[Portal.FDE].lease.last_activity_at == START  # untouched


def test_1559_t05_rapid_switching_does_not_extend_either_inactivity_window() -> None:
    admin_lease = lease(Portal.ADMIN)
    fde_lease = lease(Portal.FDE)
    session = BrowserSession(
        "b1",
        {
            Portal.ADMIN: PortalContextState(admin_lease, True),
            Portal.FDE: PortalContextState(fde_lease, False),
        },
    )
    t1 = switch(
        session,
        Portal.FDE,
        current_binding=fde_lease.binding,
        current_limits=(fde_lease.limits,),
        now=START + timedelta(minutes=1),
    ).session
    t2 = switch(
        t1,
        Portal.ADMIN,
        current_binding=admin_lease.binding,
        current_limits=(admin_lease.limits,),
        now=START + timedelta(minutes=2),
    ).session
    assert t2.contexts[Portal.ADMIN].lease.last_activity_at == START
    assert t2.contexts[Portal.FDE].lease.last_activity_at == START


def test_1559_t06_background_traffic_never_extends_idle() -> None:
    session = one_context(Portal.FDE)
    updated, decision = admit(
        session,
        Portal.FDE,
        current_binding=session.contexts[Portal.FDE].lease.binding,
        current_limits=(limits_for_portal(Portal.FDE),),
        now=START + timedelta(minutes=5),
    )
    assert decision.denial is None
    assert updated.contexts[Portal.FDE].lease.last_activity_at == START


def test_1559_t07_a_suspended_contexts_identifier_is_rejected_when_replayed() -> None:
    session = one_context(Portal.FDE, active=False)
    with pytest.raises(PermissionError):
        admit(
            session,
            Portal.FDE,
            current_binding=session.contexts[Portal.FDE].lease.binding,
            current_limits=(limits_for_portal(Portal.FDE),),
            now=START,
        )


def test_1559_t11_revoking_a_suspended_context_blocks_later_reactivation() -> None:
    admin_lease = lease(Portal.ADMIN)
    fde_lease = lease(Portal.FDE)
    session = BrowserSession(
        "b1",
        {
            Portal.ADMIN: PortalContextState(admin_lease, True),
            Portal.FDE: PortalContextState(fde_lease, False),
        },
    )
    revoked = sign_out(session, Portal.FDE)
    result = switch(
        revoked,
        Portal.FDE,
        current_binding=fde_lease.binding,
        current_limits=(fde_lease.limits,),
        now=START,
    )
    assert result.denial == SwitchDenial.REAUTH_REQUIRED


def test_1559_t12_failed_switch_keeps_a_valid_original_active() -> None:
    admin_lease = lease(Portal.ADMIN)
    session = BrowserSession("b1", {Portal.ADMIN: PortalContextState(admin_lease, True)})
    result = switch(
        session,
        Portal.FDE,
        current_binding=binding(Portal.FDE),
        current_limits=(limits_for_portal(Portal.FDE),),
        now=START,
    )
    assert result.denial == SwitchDenial.REAUTH_REQUIRED
    assert result.session.active_portal == Portal.ADMIN  # original untouched, still valid


def test_1559_t13_super_admin_is_not_a_representable_portal() -> None:
    assert set(Portal) == {Portal.ADMIN, Portal.FDE}
    with pytest.raises(ValueError):
        BrowserSession("b1", {"super-admin": PortalContextState(lease(Portal.ADMIN), True)})  # type: ignore[dict-item]


def test_1559_t15_sign_out_tiers_revoke_exactly_the_intended_contexts() -> None:
    session = BrowserSession(
        "b1",
        {
            Portal.ADMIN: PortalContextState(lease(Portal.ADMIN), True),
            Portal.FDE: PortalContextState(lease(Portal.FDE), False),
        },
    )
    tier1 = sign_out(session, Portal.ADMIN)
    assert tier1.contexts[Portal.ADMIN].lease.revoked
    assert not tier1.contexts[Portal.FDE].lease.revoked
    tier2 = sign_out_all(session)
    assert tier2.contexts[Portal.ADMIN].lease.revoked
    assert tier2.contexts[Portal.FDE].lease.revoked
    assert tier2.active_portal is None


def test_at_most_one_active_context_is_a_structural_invariant() -> None:
    with pytest.raises(ValueError):
        BrowserSession(
            "b1",
            {
                Portal.ADMIN: PortalContextState(lease(Portal.ADMIN), True),
                Portal.FDE: PortalContextState(lease(Portal.FDE), True),
            },
        )


def test_switch_to_the_already_active_portal_is_a_no_op_denial() -> None:
    session = one_context(Portal.ADMIN)
    result = switch(
        session,
        Portal.ADMIN,
        current_binding=session.contexts[Portal.ADMIN].lease.binding,
        current_limits=(limits_for_portal(Portal.ADMIN),),
        now=START,
    )
    assert result.denial == SwitchDenial.SAME_PORTAL
    assert result.session == session


def test_admit_unknown_portal_raises() -> None:
    session = one_context(Portal.ADMIN)
    with pytest.raises(KeyError):
        admit(
            session,
            Portal.FDE,
            current_binding=binding(Portal.FDE),
            current_limits=(limits_for_portal(Portal.FDE),),
            now=START,
        )


def test_limits_for_portal_matches_session_policy_defaults() -> None:
    assert limits_for_portal(Portal.FDE) == defaults(SessionRole.FDE)
    assert limits_for_portal(Portal.ADMIN) == defaults(SessionRole.ADMIN)


def test_1559_t10_an_expired_context_cannot_be_restored_via_a_stale_sso_candidate() -> None:
    """A "silent SSO" candidate carries the SAME old `authenticated_at` as the context it would
    replace (no real re-authentication happened) — `replacement_is_fresh` (reused unchanged from
    `session_policy.py`) refuses it exactly as it already does for the single-portal case."""
    limits = limits_for_portal(Portal.ADMIN)
    expired = lease(Portal.ADMIN, at=START - limits.absolute - timedelta(minutes=1))
    session = BrowserSession(
        "b1",
        {
            Portal.FDE: PortalContextState(lease(Portal.FDE), True),
            Portal.ADMIN: PortalContextState(expired, False),
        },
    )
    stale_candidate = replace(expired, binding=replace(expired.binding, lease_id="new-cookie"))
    result = switch(
        session,
        Portal.ADMIN,
        current_binding=stale_candidate.binding,
        current_limits=(limits,),
        now=START,
        fresh_candidate=stale_candidate,
        challenge_started_at=START,
    )
    assert result.denial == SwitchDenial.REAUTH_REQUIRED
    assert result.session == session  # the expired context was NOT resurrected


def test_1559_t14_step_up_freshness_is_surfaced_per_context() -> None:
    admin_limits = limits_for_portal(Portal.ADMIN)
    stepped_up = replace(lease(Portal.ADMIN), step_up_at=START)
    session = BrowserSession("b1", {Portal.ADMIN: PortalContextState(stepped_up, True)})
    just_inside = admit(
        session,
        Portal.ADMIN,
        current_binding=stepped_up.binding,
        current_limits=(admin_limits,),
        now=START + admin_limits.step_up - timedelta(seconds=1),
    )[1]
    just_outside = admit(
        session,
        Portal.ADMIN,
        current_binding=stepped_up.binding,
        current_limits=(admin_limits,),
        now=START + admin_limits.step_up + timedelta(seconds=1),
    )[1]
    assert just_inside.step_up_fresh
    assert not just_outside.step_up_fresh


def test_switch_rotates_the_browser_session_identifier_but_not_the_family() -> None:
    session = BrowserSession(
        "cookie-1",
        {
            Portal.ADMIN: PortalContextState(lease(Portal.ADMIN), True),
            Portal.FDE: PortalContextState(lease(Portal.FDE), False),
        },
    )
    assert session.family_id == "cookie-1"
    result = switch(
        session,
        Portal.FDE,
        current_binding=session.contexts[Portal.FDE].lease.binding,
        current_limits=(limits_for_portal(Portal.FDE),),
        now=START,
        rotate_to="cookie-2",
    )
    assert result.denial is None
    assert result.session.browser_session_id == "cookie-2"
    assert result.session.family_id == "cookie-1"  # the stable lookup key never changes


def test_a_failed_switch_rotates_nothing() -> None:
    session = one_context(Portal.ADMIN)
    result = switch(
        session,
        Portal.FDE,
        current_binding=binding(Portal.FDE),
        current_limits=(limits_for_portal(Portal.FDE),),
        now=START,
        rotate_to="would-be-new-cookie",
    )
    assert result.denial == SwitchDenial.REAUTH_REQUIRED
    assert result.session.browser_session_id == session.browser_session_id
