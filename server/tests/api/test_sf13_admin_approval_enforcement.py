"""SF-13: mandatory approval for the admin role (docs/security/sf-13-mandatory-admin-approval-enforcement-contract.md).

When `REQUIRE_ADMIN_APPROVAL` is ON, no generic route may grant or elevate to `sbam-admin`; admins are
created only through the approval flow. OFF (default) keeps the legacy additive behaviour. SQLite + the real
app, no Docker. The invitation and membership-invitation vectors are exercised through the real endpoints; the
guard that every vector shares (`guard_privileged_grant`) is proved exhaustively as a unit, since
`invite_user`, `apply_update_user`, `apply_create` and the routed twins all call it identically.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from invitations_harness import InvitationWorld
from sbam_api.core.conventions import ApiError, admin_requires_approval, guard_privileged_grant
from sbam_contracts.api import ErrorCode


@pytest.fixture
def w(tmp_path: Path) -> Iterator[InvitationWorld]:
    world = InvitationWorld(tmp_path)
    yield world
    world.client.close()


def _flag(w: InvitationWorld, on: bool) -> None:
    w.client.app.state.settings.require_admin_approval = on  # type: ignore[attr-defined]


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
    assert "approval" in err.detail.lower()


# --- the real invitation vectors (legacy create + membership create) ---------------------------


def test_sf13a_invitation_with_admin_is_refused_when_on_allowed_when_off(w: InvitationWorld) -> None:
    _flag(w, True)
    res = _create(w, ["sbam-admin"])
    assert res.status_code == 403
    assert res.json()["code"] == ErrorCode.FORBIDDEN.value
    # fde is unaffected even with the policy on
    assert _create(w, ["sbam-fde"], path="/admin/invitations").status_code == 201
    # off: the legacy additive path still creates the admin invitation
    _flag(w, False)
    assert w.call(
        "POST", "/admin/invitations", w.admin_a(), json={"email": "a2@example.com", "roles": ["sbam-admin"]}
    ).status_code == 201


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


def test_sf13g_flag_defaults_off_so_the_baseline_is_additive(w: InvitationWorld) -> None:
    # default from make_settings: the policy is OFF unless turned on
    assert w.client.app.state.settings.require_admin_approval is False  # type: ignore[attr-defined]
    assert _create(w, ["sbam-admin"]).status_code == 201
