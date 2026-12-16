# ruff: noqa: E501
"""The routed invitation lifecycle end to end on real PostgreSQL (the owner's onboarding journey, API side):
invitation (accepted) -> discovery -> provisioning as the tenant JOB login (provider, mirror routine) -> the invited
person signs in with a verified mailbox -> central admission ALLOWs the now-ACTIVE member -> the workspace answers.
Before activation the same token is refused (no membership / INVITED is never admitted), and an unverified-mailbox
token never activates anything. Keycloak is a fake provider; the accept step has its own suite (test_invitation_accept_*).
"""

import uuid
from datetime import UTC, datetime, timedelta

from joined_pg_harness import World, _gated, fde_token, scalar, world
from sbam_api.db.repository import TenantContext
from sbam_api.identity.invitation_discovery import discover
from sbam_api.identity.invitation_provisioning import step
from sbam_api.identity.provisioning_mirror_repository import RoutineMirror
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_api.tenancy.provisioning import install_provisioning_mirror
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from test_db_routing_on_postgres import TENANT_A
from test_provisioning_job_postgres import Provider


def _token(w: World, sub: uuid.UUID, email: str, verified: bool, sid: str) -> str:
    return w.realm.token(
        sub, tenant_id=[str(TENANT_A)], sid=sid, auth_time=int(datetime.now(UTC).timestamp()), azp="sbam-fde",
        acr="1", email=email, email_verified=verified, realm_access={"roles": ["sbam-fde"]},
    )  # fmt: skip


def test_onb01_an_accepted_invitation_provisions_one_member_who_then_signs_in_to_the_workspace(
    world: World,
) -> None:
    admin, invitation = uuid.uuid4(), uuid.uuid4()
    email = f"onb-{invitation.hex[:8]}@example.test"
    with world.root() as c:
        c.execute(
            "UPDATE sbam.tenants SET keycloak_org_id=%s WHERE id=%s", (str(uuid.uuid4()), TENANT_A)
        )
        c.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,row_version) VALUES(%s,%s,%s,%s,ARRAY['sbam-admin'],'ACTIVE',1)",
            (admin, TENANT_A, str(admin), f"adm-{invitation.hex[:8]}@example.test"),
        )
        c.execute(
            "INSERT INTO sbam.invitations(id,tenant_id,email,roles,membership,state,token_hash,expires_at,accepted_at,created_by,row_version,resend_count) "
            "VALUES(%s,%s,%s,ARRAY['sbam-fde'],false,'ACCEPTED',%s,now()+interval '1 day',now(),%s,1,0)",
            (invitation, TENANT_A, email, uuid.uuid4().hex * 2, str(admin)),
        )
    admin_engine = create_engine(
        (
            world.dsn.replace("postgresql://", "postgresql+psycopg://", 1)
            if "+psycopg" not in world.dsn
            else world.dsn
        ),
        poolclass=NullPool,
    )
    with admin_engine.begin() as conn:
        install_provisioning_mirror(conn)
    admin_engine.dispose()

    provider = Provider()
    subject = uuid.UUID(provider.subject)
    before = _gated(world, "GET", "/projects", _token(world, subject, email, True, "onb-pre"))
    assert before.status_code in {401, 403, 404}, before.text  # no membership yet: nobody to admit

    def jobs() -> Session:  # the tenant's own JOB login, as the provisioning worker gets it
        return world.manager.checkout(TENANT_A, PrincipalPurpose.JOB)

    ctx = TenantContext(TENANT_A)
    assert discover(jobs, ctx) == 1
    with world.root() as c:
        row = c.execute(
            "SELECT id FROM sbam.identity_provisioning_operations WHERE source_id=%s", (invitation,)
        ).fetchone()
        assert row is not None
        op = uuid.UUID(str(row[0]))
    outcomes = [
        step(
            jobs,
            ctx,
            op,
            provider,
            clock=lambda: datetime.now(UTC) + timedelta(seconds=0),
            mirror=RoutineMirror(),
        )
        for _ in range(3)
    ]
    assert outcomes == ["PREPARED", "ACTIVE", "COMPLETE"]
    status = scalar(
        world,
        "SELECT status FROM sbam.users WHERE tenant_id=%s AND lower(email)=%s",
        (TENANT_A, email),
    )
    assert status == "ACTIVE"  # activated SERVER-SIDE, before any sign-in
    member_id = scalar(
        world, "SELECT id FROM sbam.users WHERE tenant_id=%s AND lower(email)=%s", (TENANT_A, email)
    )

    # first sign-in: admitted, workspace answers (the token's sub is the provisioned Keycloak subject)
    token = _token(
        world,
        uuid.UUID(
            str(scalar(world, "SELECT keycloak_sub FROM sbam.users WHERE id=%s", (member_id,)))
        ),
        email,
        True,
        "onb-1",
    )
    res = _gated(world, "GET", "/projects", token)
    assert res.status_code == 200, res.text
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.users WHERE tenant_id=%s AND lower(email)=%s",
            (TENANT_A, email),
        )
        == 1
    )


def test_onb02_under_routing_the_direct_admin_invite_creates_the_durable_invitation_and_no_orphan_member(
    world: World,
) -> None:
    """The routed `/admin/users/invite` is the invitation lifecycle: one PENDING invitation (accept link mailed), NO users row
    and NO Keycloak account yet, so nobody is left INVITED-but-unadmittable. Provisioning later activates server-side (onb01).
    """
    from joined_pg_harness import joined, key
    from test_joined_route_postgres import _token as _admin_token

    email = f"onb02-{uuid.uuid4().hex[:8]}@example.test"
    token = _admin_token(world, "onb02")
    world.gated_app.state.settings.db_routing = (
        "on"  # this app instance stands for a routed deployment
    )
    assert (
        _gated(world, "GET", "/admin/projects", token).status_code == 200
    )  # enrol the admin session
    with joined(world):
        res = _gated(
            world,
            "POST",
            "/admin/users/invite",
            token,
            json={"email": email, "roles": ["sbam-fde"]},
            headers={"Idempotency-Key": key("op-onb02")},
        )
    assert res.status_code == 201, res.text
    body = res.json()
    assert (
        body["status"] == "INVITED"
        and body["email"] == email
        and body["portal_roles"] == ["sbam-fde"]
    )
    assert (
        scalar(
            world,
            "SELECT state FROM sbam.invitations WHERE tenant_id=%s AND lower(email)=%s",
            (TENANT_A, email),
        )
        == "PENDING"
    )
    assert (
        str(
            scalar(
                world,
                "SELECT id FROM sbam.invitations WHERE tenant_id=%s AND lower(email)=%s",
                (TENANT_A, email),
            )
        )
        == body["id"]
    )
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.users WHERE tenant_id=%s AND lower(email)=%s",
            (TENANT_A, email),
        )
        == 0
    )
    # no joined runtime mounted under routing: fail closed (the legacy direct invite must not run)
    res = _gated(
        world,
        "POST",
        "/admin/users/invite",
        token,
        json={"email": "x" + email, "roles": ["sbam-fde"]},
    )
    assert res.status_code == 503, res.text
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.invitations WHERE tenant_id=%s AND lower(email)=%s",
            (TENANT_A, "x" + email),
        )
        == 0
    )
    world.gated_app.state.settings.db_routing = "off"


def test_onb03_post_admin_invitations_under_routing_returns_201(world: World) -> None:
    from joined_pg_harness import joined, key
    from test_joined_route_postgres import _token as _admin_token

    email = f"onb03-{uuid.uuid4().hex[:8]}@example.test"
    token = _admin_token(world, "onb03")
    world.gated_app.state.settings.db_routing = "on"
    assert _gated(world, "GET", "/admin/projects", token).status_code == 200
    with joined(world):
        res = _gated(
            world,
            "POST",
            "/admin/invitations",
            token,
            json={"email": email, "roles": ["sbam-fde"]},
            headers={"Idempotency-Key": key("op-onb03")},
        )
    world.gated_app.state.settings.db_routing = "off"
    assert res.status_code == 201, res.text
