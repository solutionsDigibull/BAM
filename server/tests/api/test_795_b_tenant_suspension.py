"""#795 phase B: suspending a tenant ends its users' access on the next request and in Keycloak.

A suspension marks every ACTIVE or INVITED user of the tenant for Keycloak convergence (the A-13
mark), drops their auth-state cache entries (#670), and logs out up to RELAY_BATCH of them inline;
the rest, and any failure, are left to the relay. Accounts stay enabled, so reactivating the tenant
restores access with no Keycloak call. SQLite and a fake Keycloak admin API, as in test_rbac.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sbam_api.core.auth_cache import AuthStateCache
from sbam_api.identity.idp_sync import RELAY_BATCH
from sbam_api.identity.models import Tenant, User
from sbam_contracts.identity import UserStatus
from sqlalchemy import select
from test_auth import ADMIN_A, FDE_A1, TENANT_A, TENANT_B
from test_identity import ROOT, SUPER
from test_projects import ADMIN, ADMIN_B
from test_rbac import FDE
from test_rbac import Harness as RbacHarness


class Harness(RbacHarness):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        assert self.call("GET", "/me", self.admin_b()).status_code == 200  # mirror tenant B

    def root(self) -> str:
        return self.realm.token(ROOT, **SUPER)

    def suspend(self, status: str = "SUSPENDED", tenant: uuid.UUID = TENANT_A) -> Any:
        with self.sessions() as s:
            row = s.get(Tenant, tenant)
            assert row is not None
            version = row.row_version
        return self.call(
            "PATCH",
            f"/admin/tenants/{tenant}",
            self.root(),
            headers={"if-match": f'"{version}"'},
            json={"status": status},
        )

    def logged_out(self) -> list[str]:
        return [c[1] for c in self.users.calls if c[0] == "logout"]

    def pending_of(self, tenant: uuid.UUID) -> int:
        with self.sessions() as s:
            rows = s.scalars(select(User).where(User.tenant_id == tenant))
            return sum(1 for r in rows if r.idp_sync_pending_at is not None)

    def sid_token(self, sub: uuid.UUID, claims: dict[str, Any], sid: str, **extra: Any) -> str:
        return self.realm.token(sub, sid=sid, **claims, **extra)


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def test_795_b_t01_suspending_a_tenant_logs_out_its_users_only(h: Harness) -> None:
    res = h.suspend()
    assert res.status_code == 200, res.text

    assert sorted(h.logged_out()) == sorted([str(ADMIN_A), str(FDE_A1)])
    assert str(ADMIN_B) not in h.logged_out()
    assert not [c for c in h.users.calls if c[0] == "set_enabled" and c[2] == "False"]
    assert h.pending_of(TENANT_A) == 0  # converged inline
    for token in (h.admin_a(), h.fde_a1()):
        refused = h.call("GET", "/me", token)
        assert refused.status_code == 403
        assert refused.json()["code"] == "TENANT_SUSPENDED"
    assert h.call("GET", "/me", h.admin_b()).status_code == 200


def test_795_b_t02_a_cached_session_is_refused_on_the_next_request(h: Harness) -> None:
    auth = h.client.app.state.auth  # type: ignore[attr-defined]
    auth.state_cache = AuthStateCache(3600)  # far past the test: only invalidation can refresh
    fde = h.sid_token(FDE_A1, FDE, "s-fde")
    admin = h.sid_token(ADMIN_A, ADMIN, "s-admin")
    other = h.sid_token(ADMIN_B, ADMIN, "s-b", tenant_id=[str(TENANT_B)])
    for token in (fde, admin, other):
        assert h.call("GET", "/me", token).status_code == 200
    assert auth.state_cache.get(str(FDE_A1), "s-fde") is not None  # really cached

    assert h.suspend().status_code == 200

    for token in (fde, admin):
        refused = h.call("GET", "/me", token)
        assert refused.status_code == 403
        assert refused.json()["code"] == "TENANT_SUSPENDED"
    assert h.call("GET", "/me", other).status_code == 200  # tenant B keeps its cache


def test_795_b_t03_keycloak_down_still_suspends_and_the_relay_logs_out(h: Harness) -> None:
    h.users.fail = {"logout"}
    assert h.suspend().status_code == 200

    refused = h.call("GET", "/me", h.fde_a1())
    assert refused.status_code == 403  # the database refuses at once
    assert h.logged_out() == []
    assert h.pending_of(TENANT_A) == 2  # left for the relay

    h.users.fail = set()
    assert h.relay(minutes=2) == (2, 0)
    assert sorted(h.logged_out()) == sorted([str(ADMIN_A), str(FDE_A1)])
    assert h.pending_of(TENANT_A) == 0


def test_795_b_t04_reactivating_the_tenant_restores_access_with_no_keycloak_call(
    h: Harness,
) -> None:
    assert h.suspend().status_code == 200
    calls = len(h.users.calls)

    assert h.suspend("ACTIVE").status_code == 200

    assert len(h.users.calls) == calls  # nothing was disabled, so nothing to re-enable
    assert h.call("GET", "/me", h.fde_a1()).status_code == 200
    assert h.call("GET", "/me", h.admin_a()).status_code == 200


def test_795_b_t05_suspending_twice_is_a_no_op(h: Harness) -> None:
    assert h.suspend().status_code == 200
    calls, events = len(h.users.calls), len(h.audit.events)

    again = h.suspend()

    assert again.status_code == 200
    assert len(h.users.calls) == calls
    assert len(h.audit.events) == events
    assert h.pending_of(TENANT_A) == 0


def test_795_b_t06_a_big_tenant_converges_relay_batch_inline_and_the_rest_by_relay(
    h: Harness,
) -> None:
    extra = RELAY_BATCH + 1 - 2  # admin-a and fde-a1 already exist: RELAY_BATCH + 1 in all
    with h.sessions() as s:
        s.add_all(
            User(
                id=uuid.uuid4(),
                tenant_id=TENANT_A,
                keycloak_sub=str(uuid.uuid4()),
                email=f"fde{i}@a.test",
                portal_roles=["sbam-fde"],
                status=UserStatus.ACTIVE.value,
            )
            for i in range(extra)
        )
        s.add(  # a deactivated user is already logged out: not marked again
            User(
                id=uuid.uuid4(),
                tenant_id=TENANT_A,
                keycloak_sub=str(uuid.uuid4()),
                email="gone@a.test",
                portal_roles=["sbam-fde"],
                status=UserStatus.DEACTIVATED.value,
            )
        )
        s.commit()

    assert h.suspend().status_code == 200

    assert len(h.logged_out()) == RELAY_BATCH
    assert h.pending_of(TENANT_A) == 1
    assert h.relay(minutes=2) == (1, 0)
    assert len(set(h.logged_out())) == RELAY_BATCH + 1
    assert h.pending_of(TENANT_A) == 0
