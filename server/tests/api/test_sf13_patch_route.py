"""SF-13 end to end on the real route: `PATCH /admin/users/{id}` must refuse an admin ELEVATION when
admin approval is enforced, and must not when it is off (dev). Demotion stays allowed.

The unit tests pin `guard_privileged_grant` and the settings (a deployed environment refuses
`REQUIRE_ADMIN_APPROVAL=off`); this pins that the route actually calls the guard with the setting.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from test_auth import FDE_A1
from test_rbac import Harness


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def _enforce(h: Harness, mode: str) -> None:
    settings = h.client.app.state.settings  # type: ignore[attr-defined]
    object.__setattr__(settings, "require_admin_approval", mode)


def test_sf13_patch_t01_elevation_to_admin_is_refused_when_enforced(h: Harness) -> None:
    _enforce(h, "on")
    before = h.user(FDE_A1)

    res = h.patch(FDE_A1, {"roles": ["sbam-admin"]}, version=before["row_version"])

    assert res.status_code == 403, res.text
    after = h.user(FDE_A1)
    assert (
        "sbam-admin" not in after["portal_roles"] and after["row_version"] == before["row_version"]
    )


def test_sf13_patch_t02_elevation_is_allowed_only_when_the_control_is_off(h: Harness) -> None:
    _enforce(h, "off")
    before = h.user(FDE_A1)

    res = h.patch(FDE_A1, {"roles": ["sbam-admin"]}, version=before["row_version"])

    assert res.status_code == 200, res.text  # dev-only compatibility: the control really gates


def test_sf13_patch_t03_auto_in_a_deployed_environment_is_enforced(h: Harness) -> None:
    from sbam_api.core.settings import admin_approval_required

    settings = h.client.app.state.settings  # type: ignore[attr-defined]
    object.__setattr__(settings, "require_admin_approval", "auto")
    object.__setattr__(settings, "sbam_env", "production")
    assert admin_approval_required(settings) is True
    before = h.user(FDE_A1)

    res = h.patch(FDE_A1, {"roles": ["sbam-admin"]}, version=before["row_version"])

    assert res.status_code == 403, res.text
