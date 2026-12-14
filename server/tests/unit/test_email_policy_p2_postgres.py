# ruff: noqa: E501
"""Email-domain policy P2 on real PostgreSQL: the provisioning authority routines re-check the tenant policy.

Skipped unless a scratch cluster is provided (tester-run gate, like test_email_policy_postgres.py)."""

import pytest
from sbam_api.tenancy.provisioning import install_email_policy_authority
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_central_authority_postgres import A, World, w  # noqa: F401
from test_provisioning_mirror_postgres import Op, jw  # noqa: F401

pytest_plugins = ("test_project_tenant_root_postgres",)


def allow_only(world: World, domain: str) -> None:
    with world.root() as c:
        c.execute("DELETE FROM sbam.tenant_email_domain WHERE tenant_id=%s", (A,))
        c.execute("DELETE FROM sbam.tenant_email_policy WHERE tenant_id=%s", (A,))
        c.execute(
            "INSERT INTO sbam.tenant_email_policy(id,tenant_id,mode,row_version) VALUES(gen_random_uuid(),%s,'allowlist',1)",
            (A,),
        )
        c.execute(
            "INSERT INTO sbam.tenant_email_domain(id,tenant_id,domain,kind,row_version) VALUES(gen_random_uuid(),%s,%s,'company',1)",
            (A, domain),
        )


@pytest.fixture
def pw(jw):  # type: ignore[no-untyped-def]  # noqa: F811
    engine = create_engine(
        jw.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    try:
        with (
            engine.begin() as conn
        ):  # the installer needs a SQLAlchemy connection, not World.root()
            install_email_policy_authority(conn)
    finally:
        engine.dispose()
    return jw


def test_p2pg01_an_ineligible_invitation_never_creates_or_activates_a_mirror(pw: World) -> None:
    op = Op(pw)
    allow_only(pw, "elsewhere.example")
    with pytest.raises(Exception, match="authority refused"):
        op.call("CREATE_INVITED")  # source_ok is false: the routine refuses, nothing is created
    assert op.users() == []


def test_p2pg02_an_eligible_invitation_provisions_then_a_tightened_policy_stops_activation(
    pw: World,
) -> None:
    op = Op(pw)
    allow_only(pw, "example.test")
    assert op.call("CREATE_INVITED") == "INVITED"
    op.prepared()
    allow_only(pw, "elsewhere.example")  # the policy tightened before activation
    with pytest.raises(Exception, match="authority refused"):
        op.call("ACTIVATE")
    assert [u[1] for u in op.users()] == ["INVITED"]  # never ACTIVE
    assert op.call("DEACTIVATE_REFUSED") == "DEACTIVATED"  # the server-decided refusal
    allow_only(pw, "example.test")  # re-adding the domain does not resurrect a deactivated mirror
    assert [u[1] for u in op.users()] == ["DEACTIVATED"]


def test_p2pg03_the_default_open_policy_changes_nothing(pw: World) -> None:
    op = Op(pw)
    assert op.call("CREATE_INVITED") == "INVITED"
    op.prepared()
    assert op.call("ACTIVATE") == "ACTIVE"
