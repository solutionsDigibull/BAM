"""Revocation fencing across EVERY mutating route (writer migration evidence, route level).

A revoked, idle or signed-out-everywhere session must be refused before any handler runs. The gate
is the single central admission point every request passes (`current_user`), so the proof is
generic: for each mutating operation in the RBAC matrix that a role may legitimately perform, with
the session gate answering "revoked", the response is 401 SESSION_EXPIRED, the gate was consulted,
and NOT ONE row, Temporal start or Keycloak call changed. A second gate that admits and then revokes
between two requests proves the fence takes effect on the very next request (no cached grant).

This does not replace per-writer joined-command evidence (docs/implementation/writer-contracts.md):
it is the route-level guarantee that no TENANT HTTP writer can act on a dead session. The platform
operator gap is recorded below.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from rbac_world import ROLES, World, load_matrix
from sbam_api.core.auth import CurrentUser
from sbam_api.identity.repositories.session_leases import session_expired

MATRIX = load_matrix()
MUTATING = ("POST", "PUT", "PATCH", "DELETE")
# (operation, role) pairs where the matrix says the role may perform the mutation.
# KNOWN GAP, recorded and fenced by strict xfail: a platform operator (super-admin, no tenant) is
# not admitted through the tenant session gate at all (`SqlSessionGate.admit` returns None), so its
# session is never checked for revocation or idle expiry. It has no business writes (only logout,
# logout-all, session/continue). The fix is the central operator authority (restricted internal
# channel, ADR 0049), which is not built yet; this test starts passing the day it is, and strict
# mode then forces the marker to be removed.
OPERATOR_GAP = pytest.mark.xfail(
    strict=True, reason="platform-operator sessions are not enforced (operator authority unbuilt)"
)
PAIRS = [
    (op, role)
    for op, route in MATRIX.items()
    if route.request.method in MUTATING
    for role in ROLES
    if route.expect[role].status < 300
]
ALLOWED = [
    pytest.param(op, role, id=f"{op}-{role}", marks=[OPERATOR_GAP] if role == "super_admin" else [])
    for op, role in PAIRS
]


class Revoked:
    """A session gate whose session is revoked: every admission is refused, and counted."""

    def __init__(self) -> None:
        self.consulted = 0

    def admit(self, user: CurrentUser, request: Any) -> object:
        self.consulted += 1
        raise session_expired("revoked")

    def revoke_current(self, user: CurrentUser) -> None:
        return None


class RevokedAfter:
    """Admits the first `n` requests, then the session is revoked (a concurrent logout-all)."""

    def __init__(self, n: int) -> None:
        self.left = n
        self.refused = 0

    def admit(self, user: CurrentUser, request: Any) -> object | None:
        if self.left > 0:
            self.left -= 1
            return None
        self.refused += 1
        raise session_expired("revoked")

    def revoke_current(self, user: CurrentUser) -> None:
        return None


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    w = World(tmp_path)
    yield w
    w.client.close()


def test_fence_t01_the_proof_is_not_vacuous() -> None:
    assert len(PAIRS) >= 70 and len({op for op, _ in PAIRS}) >= 20, "too few mutations to fence"
    assert {m for _, m in ((o, MATRIX[o].request.method) for o in MATRIX) if m in MUTATING} == set(
        MUTATING
    )


@pytest.mark.parametrize(("operation_id", "role"), ALLOWED)
def test_fence_t02_a_revoked_session_is_refused_before_any_write(
    world: World, operation_id: str, role: str
) -> None:
    gate = Revoked()
    world.app.state.auth.sessions = gate
    before = world.side_effects()

    res = world.send(role, MATRIX[operation_id].request)

    assert res.status_code == 401, f"{role}: {res.status_code} {res.text[:200]}"
    assert res.json().get("code") == "SESSION_EXPIRED" or "SESSION" in res.text.upper()
    assert gate.consulted == 1, "the session authority was not consulted exactly once"
    assert world.side_effects() == before, "a revoked session changed state"


def test_fence_t03_a_revocation_between_requests_takes_effect_on_the_very_next_one(
    world: World,
) -> None:
    mutations = [(op, role) for op, role in PAIRS if role == "admin_a"][:6]
    assert mutations
    gate = RevokedAfter(1)
    world.app.state.auth.sessions = gate
    first_op, first_role = mutations[0]
    first = world.send(first_role, MATRIX[first_op].request)  # admitted: normal behaviour
    assert first.status_code != 401
    before = world.side_effects()
    for op, role in mutations[1:]:
        assert world.send(role, MATRIX[op].request).status_code == 401
    assert world.side_effects() == before
    assert gate.refused == len(mutations) - 1
