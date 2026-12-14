"""Tenant email-domain policy P2: the provisioning activation path, direct on SQLite.

The routines are covered statically in test_email_policy_p2_routines.py and on Postgres by the
tester-run gate (test_email_policy_p2_postgres.py)."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from invitation_execution import World


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    w = World(tmp_path / "execution.sqlite")
    yield w
    w.engine.dispose()


def test_p2_t01_an_ineligible_address_never_provisions_or_activates(world: World) -> None:
    world.allow_only("elsewhere.example")  # recipient@example.test is NOT on the list
    assert world.run() == "REFUSED"
    assert not world.calls  # no provider call, no mirror row
    assert world.row().attempts == 0


def test_p2_t02_an_eligible_address_provisions_as_before(world: World) -> None:
    world.allow_only("example.test")
    assert world.run() == "PREPARED"
    assert world.run() == "ACTIVE"
    assert world.run() == "COMPLETE"


def test_p2_t03_a_policy_tightened_mid_flight_stops_activation_and_readmitting_resumes(
    world: World,
) -> None:
    assert world.run() == "PREPARED"  # created while the tenant was open
    world.allow_only("elsewhere.example")  # then the policy tightened
    assert world.run() == "REFUSED"  # before any provider call, like every other revoked authority
    assert world.calls == ["PENDING"]  # the provider was never asked to activate
    from sbam_api.identity.models import User

    with world.sessions() as s:
        user = s.get(User, world.subject)
        assert user is not None and user.status == "INVITED"  # the mirror never became ACTIVE
    with world.sessions() as s:  # the admin re-adds the domain: the same operation resumes
        from sbam_api.email_policy.models import TenantEmailDomain

        s.add(
            TenantEmailDomain(tenant_id=world.ctx.tenant_id, domain="example.test", kind="company")
        )
        s.commit()
    assert world.run() == "ACTIVE"
