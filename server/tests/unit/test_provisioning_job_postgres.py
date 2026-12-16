# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""The provisioning executor as a real tenant JOB login (routing ON): discover, claim, authorize, provider, mirror
routine, checkpoint. The JOB has no DML on `users`; every membership write is the reviewed routine under the held
lease. Proves the JOB authority path itself, not the database owner."""

import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from sbam_api.db.repository import TenantContext
from sbam_api.identity.invitation_discovery import discover
from sbam_api.identity.invitation_provisioning import step
from sbam_api.identity.provisioning_mirror_repository import RoutineMirror
from sbam_api.identity.provisioning_provider import ProvisioningTarget, ProvisioningUnavailableError
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from test_central_authority_postgres import UA, A, World, w
from test_provisioning_mirror_postgres import jw

pytest_plugins = ("test_project_tenant_root_postgres",)


class Provider:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.fail: str | None = None
        self.subject = str(uuid.uuid4())

    def prepare(self, target: ProvisioningTarget) -> str:
        self.calls.append("PENDING")
        if self.fail == "PENDING":
            raise ProvisioningUnavailableError()
        return self.subject

    def activate(self, target: ProvisioningTarget, subject: str) -> None:
        self.calls.append("PREPARED")

    def deliver_setup(self, target: ProvisioningTarget, subject: str) -> None:
        self.calls.append("ACTIVE")


class Rig:
    def __init__(self, w: World) -> None:
        self.w, self.provider, self.ctx = w, Provider(), TenantContext(A)
        url = make_url(w.db).set(drivername="postgresql+psycopg", username=w.logins["a_job"])
        self.engine = create_engine(url, poolclass=NullPool)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        self.admin, self.invitation = uuid.uuid4(), uuid.uuid4()
        self.email = f"fde-{self.invitation.hex[:8]}@example.test"
        with w.root() as c:
            c.execute(
                "UPDATE sbam.tenants SET keycloak_org_id=%s WHERE id=%s", (str(uuid.uuid4()), A)
            )
            c.execute(
                "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,row_version) VALUES(%s,%s,%s,%s,ARRAY['sbam-admin'],'ACTIVE',1)",
                (self.admin, A, str(self.admin), f"admin-{self.invitation.hex[:8]}@example.test"),
            )
            c.execute(
                "INSERT INTO sbam.invitations(id,tenant_id,email,roles,membership,state,token_hash,expires_at,accepted_at,created_by,row_version,resend_count) "
                "VALUES(%s,%s,%s,ARRAY['sbam-fde'],false,'ACCEPTED',%s,now()+interval '1 day',now(),%s,1,0)",
                (self.invitation, A, self.email, uuid.uuid4().hex * 2, str(self.admin)),
            )

    def discover(self) -> int:
        return discover(self.sessions, self.ctx)

    def op(self) -> uuid.UUID:
        with self.w.root() as c:
            row = c.execute(
                "SELECT id FROM sbam.identity_provisioning_operations WHERE source_id=%s",
                (self.invitation,),
            ).fetchone()
        assert row is not None
        return uuid.UUID(str(row[0]))

    def run(self, offset: timedelta = timedelta(0)) -> str:
        return step(
            self.sessions,
            self.ctx,
            self.op(),
            self.provider,
            clock=lambda: datetime.now(UTC) + offset,
            mirror=RoutineMirror(),
        )

    def row(self, sql: str, *args: Any) -> Any:
        with self.w.root() as c:
            return c.execute(sql, args).fetchone()

    def member(self) -> Any:
        return self.row(
            "SELECT status, portal_roles, created_by, idp_sync_pending_at IS NOT NULL FROM sbam.users WHERE tenant_id=%s AND lower(email)=%s",
            A,
            self.email,
        )


@pytest.fixture
def rig(jw: World) -> Iterator[Rig]:
    r = Rig(jw)
    yield r
    r.engine.dispose()


def test_jx01_discover_then_three_stages_as_the_job_login_activate_exactly_one_member(
    rig: Rig,
) -> None:
    assert rig.discover() == 1 and rig.discover() == 0
    assert [rig.run() for _ in range(3)] == ["PREPARED", "ACTIVE", "COMPLETE"]
    assert rig.provider.calls == ["PENDING", "PREPARED", "ACTIVE"]
    assert rig.member() == ("ACTIVE", ["sbam-fde"], str(rig.admin), False)
    actions = [
        r[0]
        for r in rig.w.root()
        .execute(
            "SELECT action FROM sbam.audit_log WHERE correlation_id LIKE 'provisioning:%' ORDER BY at"
        )
        .fetchall()
    ]
    assert "PROVISIONING_MIRROR_CREATED" in actions and "PROVISIONING_MIRROR_ACTIVATED" in actions


def test_jx02_revoked_authority_is_refused_before_any_provider_effect(rig: Rig) -> None:
    rig.discover()
    with rig.w.root() as c:
        c.execute("UPDATE sbam.users SET portal_roles=ARRAY['sbam-fde'] WHERE id=%s", (rig.admin,))
    assert rig.run() == "REFUSED"
    assert rig.provider.calls == [] and rig.member() is None
    assert rig.row(
        "SELECT state, last_error_code FROM sbam.identity_provisioning_operations WHERE id=%s",
        rig.op(),
    ) == ("FAILED", "AUTHORIZATION_REVOKED")


def test_jx03_revoked_after_the_disabled_account_exists_deactivates_the_mirror_and_queues_sync(
    rig: Rig,
) -> None:
    rig.discover()
    assert rig.run() == "PREPARED" and rig.member()[0] == "INVITED"
    with rig.w.root() as c:
        c.execute(
            "UPDATE sbam.users SET status='DEACTIVATED' WHERE id=%s", (rig.admin,)
        )  # the creating admin is deactivated
    assert rig.run() == "REFUSED"
    assert rig.provider.calls == ["PENDING"]  # the account is never enabled
    assert rig.member() == (
        "DEACTIVATED",
        ["sbam-fde"],
        str(rig.admin),
        True,
    )  # queued for the IdP-sync relay


def test_jx04_two_executors_of_one_operation_make_one_provider_call(rig: Rig) -> None:
    rig.discover()
    barrier, out, errors = threading.Barrier(2), [], []

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            out.append(rig.run())
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors, errors
    assert rig.provider.calls == ["PENDING"] and sorted(out).count("PREPARED") == 1
    assert rig.member()[0] == "INVITED"


def test_jx05_a_failed_provider_call_retries_the_same_operation_with_no_second_member(
    rig: Rig,
) -> None:
    rig.discover()
    rig.provider.fail = "PENDING"
    assert rig.run() == "RETRY" and rig.member() is None
    rig.provider.fail = None
    assert rig.discover() == 0
    later = timedelta(minutes=30)
    assert [rig.run(later) for _ in range(3)] == ["PREPARED", "ACTIVE", "COMPLETE"]
    assert (
        rig.provider.calls == ["PENDING", "PENDING", "PREPARED", "ACTIVE"]
        and rig.member()[0] == "ACTIVE"
    )


def test_jx06_the_job_reaches_only_its_own_tenants_operations(rig: Rig) -> None:
    from test_central_authority_postgres import B

    foreign = uuid.uuid4()
    with rig.w.root() as c:  # another tenant's operation, written by the owner
        c.execute(
            "INSERT INTO sbam.identity_provisioning_operations(id,tenant_id,source_kind,source_id,request_snapshot,ownership_marker,state,checkpoint,attempts,lease_fence,created_by,row_version) "
            "VALUES(%s,%s,'INVITATION',%s,'{\"email\":\"x@example.test\",\"roles\":[\"sbam-fde\"]}'::json,%s,'PENDING','PENDING',0,0,'someone',1)",
            (foreign, B, uuid.uuid4(), uuid.uuid4()),
        )
    with rig.engine.begin() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT count(*) FROM sbam.identity_provisioning_operations WHERE id=%s", (foreign,)
            ).scalar()
            == 0
        )  # invisible
        assert (
            conn.exec_driver_sql(
                "UPDATE sbam.identity_provisioning_operations SET state='FAILED' WHERE id=%s",
                (foreign,),
            ).rowcount
            == 0
        )
    with pytest.raises(Exception, match=r"row-level security|violates"):
        with rig.engine.begin() as conn:  # and it cannot plant one in another tenant
            conn.exec_driver_sql(
                "INSERT INTO sbam.identity_provisioning_operations(id,tenant_id,source_kind,source_id,request_snapshot,ownership_marker,state,checkpoint,attempts,lease_fence,created_by,row_version) "
                "VALUES(%s,%s,'INVITATION',%s,'{\"email\":\"y@example.test\",\"roles\":[\"sbam-fde\"]}'::json,%s,'PENDING','PENDING',0,0,'someone',1)",
                (uuid.uuid4(), B, uuid.uuid4(), uuid.uuid4()),
            )
    assert rig.row(
        "SELECT state FROM sbam.identity_provisioning_operations WHERE id=%s", foreign
    ) == ("PENDING",)


def test_jx07_the_tenant_pass_discovers_advances_and_settles_in_one_call(rig: Rig) -> None:
    from sbam_api.identity.provisioning_driver import drive_tenant

    result = drive_tenant(rig.sessions, rig.ctx, rig.provider, mirror=RoutineMirror())
    assert (result.discovered, result.advanced) == (
        1,
        2,
    )  # PENDING->PREPARED->ACTIVE; COMPLETE is the third step
    assert drive_tenant(rig.sessions, rig.ctx, rig.provider, mirror=RoutineMirror()).discovered == 0
    assert rig.member()[0] == "ACTIVE" and rig.row(
        "SELECT state FROM sbam.identity_provisioning_operations WHERE id=%s", rig.op()
    ) == ("COMPLETE",)
    assert rig.provider.calls == ["PENDING", "PREPARED", "ACTIVE"]
    second = uuid.uuid4()  # a second accepted invitation whose operation has spent its retries
    with rig.w.root() as c:
        c.execute(
            "INSERT INTO sbam.invitations(id,tenant_id,email,roles,membership,state,token_hash,expires_at,accepted_at,created_by,row_version,resend_count) "
            "VALUES(%s,%s,%s,ARRAY['sbam-fde'],false,'ACCEPTED',%s,now()+interval '1 day',now(),%s,1,0)",
            (
                second,
                A,
                f"second-{second.hex[:8]}@example.test",
                uuid.uuid4().hex * 2,
                str(rig.admin),
            ),
        )
    assert rig.discover() == 1
    with rig.w.root() as c:
        c.execute(
            "UPDATE sbam.identity_provisioning_operations SET attempts=10 WHERE source_id=%s",
            (second,),
        )
    assert drive_tenant(rig.sessions, rig.ctx, rig.provider, mirror=RoutineMirror()).settled == 1
    assert rig.row(
        "SELECT state,last_error_code FROM sbam.identity_provisioning_operations WHERE source_id=%s",
        second,
    ) == ("FAILED", "RETRY_EXHAUSTED")
