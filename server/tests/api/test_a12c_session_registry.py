"""A-12c (#670): the registry routes use the request-scoped session, and A-04 ("gone on the very
next request") still holds: a deactivated user is refused at once."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from a12c_support import count_sessions, opened_by
from registry_db import sample_registry
from sbam_api.identity.models import User
from sbam_api.registry.models import RuntimeRegistryPackageRow, RuntimeRegistryRow
from sbam_api.registry.sync import sync
from sqlalchemy import select
from test_auth import ADMIN_A, FDE_A1, problem
from test_projects import ADMIN
from test_projects import Harness as ProjectsHarness


class Harness(ProjectsHarness):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        bind = self.sessions.kw["bind"]
        for table in (RuntimeRegistryRow, RuntimeRegistryPackageRow):
            table.__table__.create(bind, checkfirst=True)  # type: ignore[attr-defined]
        sync(self.sessions, sample_registry(), activate=True)

    def fde(self) -> str:
        return self.realm.token(FDE_A1)

    def registry(self) -> Any:
        return self.call("GET", "/registry", self.fde())


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    harness = Harness(tmp_path)
    assert harness.call("GET", "/me", harness.realm.token(ADMIN_A, **ADMIN)).status_code == 200
    yield harness


def test_a12c_t01_the_registry_routes_open_one_session(h: Harness) -> None:
    assert h.registry().status_code == 200  # the first request creates the users row
    count_sessions(h)
    opened, res = opened_by(h.registry)
    assert res.status_code == 200 and res.json()["packages"]
    assert opened == 1
    opened, res = opened_by(lambda: h.call("GET", "/admin/registry", h.admin_a()))
    assert res.status_code == 200 and opened == 1


def test_a12c_t02_a_deactivated_user_is_refused_on_the_very_next_request(h: Harness) -> None:
    assert h.registry().status_code == 200
    with h.sessions() as s:
        user = s.scalars(select(User).where(User.keycloak_sub == str(FDE_A1))).one()
        user_id, version = user.id, user.row_version
    res = h.call(
        "PATCH",
        f"/admin/users/{user_id}",
        h.admin_a(),
        json={"active": False},
        headers={"if-match": f'"{version}"'},
    )
    assert res.status_code == 200, res.text
    problem(h.registry(), 401, "UNAUTHENTICATED")
