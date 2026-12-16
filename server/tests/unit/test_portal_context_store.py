"""#1559 (second slice): the browser-session storage port + in-memory reference adapter."""

from datetime import UTC, datetime, timedelta

import pytest
from sbam_api.identity.portal_context_store import ConflictError, InMemoryBrowserSessionStore
from sbam_api.identity.portal_contexts import (
    BrowserSession,
    Portal,
    PortalContextState,
    SwitchDenial,
    limits_for_portal,
    switch,
)
from sbam_api.identity.session_policy import Binding, Lease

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


def two_context_session(browser_session_id: str = "cookie-1") -> BrowserSession:
    return BrowserSession(
        browser_session_id,
        {
            Portal.ADMIN: PortalContextState(lease(Portal.ADMIN), True),
            Portal.FDE: PortalContextState(lease(Portal.FDE), False),
        },
    )


def test_1559_t08_a_pre_rotation_identifier_is_rejected_after_a_switch() -> None:
    store = InMemoryBrowserSessionStore()
    session = two_context_session("cookie-1")
    stored = store.create(session)
    result = switch(
        session,
        Portal.FDE,
        current_binding=session.contexts[Portal.FDE].lease.binding,
        current_limits=(limits_for_portal(Portal.FDE),),
        now=START,
        rotate_to="cookie-2",
    )
    assert result.denial is None
    store.replace(
        previous_browser_session_id="cookie-1",
        expected_revision=stored.revision,
        updated=result.session,
    )
    # The pre-rotation cookie resolves to nothing: a 401 with no side effects, not a stale read.
    assert store.load("cookie-1") is None
    current = store.load("cookie-2")
    assert current is not None
    assert current.session.active_portal == Portal.FDE


def test_1559_t09_concurrent_switches_leave_exactly_one_consistent_context() -> None:
    store = InMemoryBrowserSessionStore()
    session = two_context_session("cookie-1")
    stored = store.create(session)

    # Two concurrent requests both read revision 1 and both decide to switch to FDE, each minting
    # its own rotated identifier (as two real requests racing on the same stale read would).
    first = switch(
        session,
        Portal.FDE,
        current_binding=session.contexts[Portal.FDE].lease.binding,
        current_limits=(limits_for_portal(Portal.FDE),),
        now=START,
        rotate_to="cookie-2a",
    )
    second = switch(
        session,
        Portal.FDE,
        current_binding=session.contexts[Portal.FDE].lease.binding,
        current_limits=(limits_for_portal(Portal.FDE),),
        now=START,
        rotate_to="cookie-2b",
    )
    assert first.denial is None and second.denial is None

    store.replace(
        previous_browser_session_id="cookie-1",
        expected_revision=stored.revision,
        updated=first.session,
    )
    with pytest.raises(ConflictError):
        store.replace(
            previous_browser_session_id="cookie-1",
            expected_revision=stored.revision,  # stale: the winner already bumped the revision
            updated=second.session,
        )
    # Exactly one identifier is live; the loser's never got persisted at all.
    assert store.load("cookie-2a") is not None
    assert store.load("cookie-2b") is None
    assert store.load("cookie-1") is None


def test_create_refuses_a_family_that_already_exists() -> None:
    store = InMemoryBrowserSessionStore()
    session = two_context_session("cookie-1")
    store.create(session)
    with pytest.raises(ConflictError):
        store.create(session)


def test_replace_refuses_an_unknown_identifier() -> None:
    store = InMemoryBrowserSessionStore()
    session = two_context_session("cookie-1")
    with pytest.raises(ConflictError):
        store.replace(
            previous_browser_session_id="never-created", expected_revision=1, updated=session
        )


def test_load_of_an_unknown_identifier_is_none_not_an_error() -> None:
    store = InMemoryBrowserSessionStore()
    assert store.load("nothing-here") is None


def test_a_failed_switch_is_never_persisted() -> None:
    store = InMemoryBrowserSessionStore()
    session = two_context_session("cookie-1")
    stored = store.create(session)
    result = switch(
        session,
        Portal.ADMIN,  # already active: a no-op denial
        current_binding=session.contexts[Portal.ADMIN].lease.binding,
        current_limits=(limits_for_portal(Portal.ADMIN),),
        now=START,
        rotate_to="would-be-cookie",
    )
    assert result.denial == SwitchDenial.SAME_PORTAL
    # Nothing to persist: the caller simply never calls replace() on a denial. Confirm the store
    # itself is untouched and the original identifier still resolves to revision 1.
    current = store.load("cookie-1")
    assert current is not None
    assert current.revision == stored.revision
    assert current.session == session
