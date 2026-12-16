"""SF-13: mandatory approval for the admin role
(docs/security/sf-13-mandatory-admin-approval-enforcement-contract.md).

When `REQUIRE_ADMIN_APPROVAL` is ON, no generic route may grant or elevate to `sbam-admin`; admins
are created only through the approval flow. OFF (default) keeps the legacy additive behaviour.
SQLite + the real app, no Docker. The invitation and membership-invitation vectors are exercised
through the real endpoints; the guard that every vector shares (`guard_privileged_grant`) is proved
exhaustively as a unit, since `invite_user`, `apply_update_user`, `apply_create` and the routed
twins all call it identically.
"""

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from invitations_harness import InvitationWorld
from sbam_api.core.conventions import ApiError, admin_requires_approval, guard_privileged_grant
from sbam_api.core.settings import Settings, admin_approval_required
from sbam_contracts.api import ErrorCode


@pytest.fixture
def w(tmp_path: Path) -> Iterator[InvitationWorld]:
    world = InvitationWorld(tmp_path)
    yield world
    world.client.close()


def _flag(w: InvitationWorld, on: bool) -> None:
    # tri-state: `on`/`off` explicit; the router resolves it via admin_approval_required.
    w.client.app.state.settings.require_admin_approval = "on" if on else "off"  # type: ignore[attr-defined]


def _invite_user(w: InvitationWorld, roles: list[str], email: str = "nu@example.com"):  # type: ignore[no-untyped-def]
    return w.call("POST", "/admin/users/invite", w.admin_a(), json={"email": email, "roles": roles})


def _create(w: InvitationWorld, roles: list[str], *, path: str = "/admin/invitations"):  # type: ignore[no-untyped-def]
    return w.call("POST", path, w.admin_a(), json={"email": "newadmin@example.com", "roles": roles})


# --- the shared guard, exhaustively (covers every vector's policy) ------------------------------


def test_sf13_guard_refuses_a_new_admin_grant_only_when_enabled() -> None:
    with pytest.raises(ApiError) as e:
        guard_privileged_grant(["sbam-admin"], enabled=True)
    assert e.value.status == 403 and e.value.code == ErrorCode.FORBIDDEN
    # mixed set still refused
    with pytest.raises(ApiError):
        guard_privileged_grant(["sbam-fde", "sbam-admin"], enabled=True)
    # disabled: additive legacy behaviour, nothing raised
    guard_privileged_grant(["sbam-admin"], enabled=False)
    # non-privileged always fine
    guard_privileged_grant(["sbam-fde"], enabled=True)


def test_sf13_guard_blocks_elevation_but_allows_demotion_and_noop() -> None:
    # elevation: did not hold admin, now would -> refused
    with pytest.raises(ApiError):
        guard_privileged_grant(["sbam-admin", "sbam-fde"], ["sbam-fde"], enabled=True)
    # already an admin, unchanged -> no-op allowed (idempotent)
    guard_privileged_grant(["sbam-admin"], ["sbam-admin"], enabled=True)
    # demotion: drops admin -> allowed
    guard_privileged_grant(["sbam-fde"], ["sbam-admin"], enabled=True)
    # unrelated role change while already admin -> allowed (admin not newly added)
    guard_privileged_grant(["sbam-admin", "sbam-fde"], ["sbam-admin"], enabled=True)


def test_sf13_error_is_a_single_forbidden_pointing_at_the_approval_flow() -> None:
    err = admin_requires_approval()
    assert err.status == 403 and err.code == ErrorCode.FORBIDDEN
    assert err.detail is not None and "approval" in err.detail.lower()


# --- the real invitation vectors (legacy create + membership create) ---------------------------


def test_sf13a_invitation_with_admin_is_refused_when_on_allowed_when_off(
    w: InvitationWorld,
) -> None:
    _flag(w, True)
    res = _create(w, ["sbam-admin"])
    assert res.status_code == 403
    assert res.json()["code"] == ErrorCode.FORBIDDEN.value
    # fde is unaffected even with the policy on
    assert _create(w, ["sbam-fde"], path="/admin/invitations").status_code == 201
    # off: the legacy additive path still creates the admin invitation
    _flag(w, False)
    assert (
        w.call(
            "POST",
            "/admin/invitations",
            w.admin_a(),
            json={"email": "a2@example.com", "roles": ["sbam-admin"]},
        ).status_code
        == 201
    )


def test_sf13b_membership_invitation_with_admin_is_refused_when_on(w: InvitationWorld) -> None:
    _flag(w, True)
    res = _create(w, ["sbam-admin"], path="/admin/memberships/invitations")
    assert res.status_code == 403 and res.json()["code"] == ErrorCode.FORBIDDEN.value
    assert _create(w, ["sbam-fde"], path="/admin/memberships/invitations").status_code == 201


def test_sf13f_super_admin_is_always_rejected_by_validation(w: InvitationWorld) -> None:
    _flag(w, True)
    assert _create(w, ["super-admin"]).status_code == 422
    _flag(w, False)
    assert _create(w, ["super-admin"]).status_code == 422


def test_sf13a2_user_invite_with_admin_is_refused_before_any_provider_call_when_on(
    w: InvitationWorld,
) -> None:
    # POST /admin/users/invite is refused with 403 BEFORE any Keycloak call (the guard precedes the
    # provider). The fde/off success paths of this route need a real IdP and are covered for the
    # invitation vector (sf13a); here the security-relevant assertion is the pre-provider refusal.
    _flag(w, True)
    res = _invite_user(w, ["sbam-admin"])
    assert res.status_code == 403 and res.json()["code"] == ErrorCode.FORBIDDEN.value


def test_sf13g_secure_default_is_auto_off_in_dev_enforced_when_deployed(w: InvitationWorld) -> None:
    # `auto` default: resolves OFF in dev/test (SBAM_ENV=development) so the baseline stays
    # additive, and ON automatically in a deployed environment (secure production default, not an
    # optional switch).
    s = w.client.app.state.settings  # type: ignore[attr-defined]
    assert s.require_admin_approval == "auto" and s.sbam_env in (
        "development",
        "dev",
        "test",
        "local",
    )
    assert admin_approval_required(s) is False  # development => off, baseline additive
    # the resolver (pure): `auto` is enforced in a deployed environment; `on` always; `off` never.
    assert (
        admin_approval_required(
            cast(Settings, SimpleNamespace(require_admin_approval="auto", sbam_env="production"))
        )
        is True
    )
    assert (
        admin_approval_required(
            cast(Settings, SimpleNamespace(require_admin_approval="on", sbam_env="development"))
        )
        is True
    )
    assert (
        admin_approval_required(
            cast(Settings, SimpleNamespace(require_admin_approval="off", sbam_env="production"))
        )
        is False
    )
