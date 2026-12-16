# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""`bam_auth.apply_provisioning_mirror_v1` (candidate): the provisioning executor's ONLY way to change the `users`
mirror, as a tenant JOB login on real PostgreSQL. The JOB has no table DML; the routine derives tenant, email and roles
from durable state and the held lease, so a stale or foreign worker, an over-grant or a takeover changes nothing.
"""

import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import psycopg
import pytest
from sbam_api.db.auth_provisioning_sql import (
    MIRROR_SIGNATURE,
    provisioning_ddl,
    provisioning_grants,
)
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_api.tenancy.provisioning import install_provisioning_mirror, provision_principal
from sbam_api.tenancy.runtime_groups import runtime_group
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_central_authority_postgres import UA, A, B, World, w

pytest_plugins = ("test_project_tenant_root_postgres",)
CALL = "SELECT bam_auth.apply_provisioning_mirror_v1(%s,%s,%s,%s,%s)"
NOW = datetime.now(UTC)


@pytest.fixture
def jw(w: World):  # type: ignore[no-untyped-def]
    engine = create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    try:
        with engine.begin() as conn:
            binding, _ = provision_principal(
                conn,
                tenant_id=A,
                purpose=PrincipalPurpose.JOB,
                generation=1,
                database=str(psycopg.conninfo.conninfo_to_dict(w.db)["dbname"]),
                valid_until=datetime.now(UTC) + timedelta(hours=2),
                operation_id=uuid.uuid4(),
            )
            w.logins["a_job"] = binding.login
            install_provisioning_mirror(conn)
        yield w
    finally:
        engine.dispose()
        with psycopg.connect(w.db, autocommit=True) as c:
            c.execute("SELECT 1")


class Op:
    def __init__(self, w: World, snapshot: str | None = None) -> None:
        self.w, self.owner, self.fence = w, uuid.uuid4(), 1
        self.admin, self.subject, self.invitation, self.id = (uuid.uuid4() for _ in range(4))
        self.email = f"fde-{self.id.hex[:8]}@example.test"
        with w.root() as c:
            c.execute(
                "UPDATE sbam.tenants SET keycloak_org_id=%s WHERE id=%s", (str(uuid.uuid4()), A)
            )
            c.execute(
                "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,row_version) VALUES(%s,%s,%s,%s,ARRAY['sbam-admin'],'ACTIVE',1)",
                (self.admin, A, str(self.admin), f"admin-{self.id.hex[:8]}@example.test"),
            )
            c.execute(
                "INSERT INTO sbam.invitations(id,tenant_id,email,roles,membership,state,token_hash,expires_at,accepted_at,created_by,row_version,resend_count) "
                "VALUES(%s,%s,%s,ARRAY['sbam-fde'],false,'ACCEPTED',%s,now()+interval '1 day',now(),%s,1,0)",
                (self.invitation, A, self.email, uuid.uuid4().hex * 2, str(self.admin)),
            )
            c.execute(
                "INSERT INTO sbam.identity_provisioning_operations(id,tenant_id,source_kind,source_id,request_snapshot,ownership_marker,state,checkpoint,"
                "attempts,lease_fence,lease_owner,lease_until,created_by,row_version) VALUES(%s,%s,'INVITATION',%s,%s::jsonb,%s,'PENDING','PENDING',1,1,%s,now()+interval '2 minutes',%s,1)",
                (
                    self.id,
                    A,
                    self.invitation,
                    snapshot or f'{{"email":"{self.email}","roles":["sbam-fde"]}}',
                    uuid.uuid4(),
                    self.owner,
                    str(self.admin),
                ),
            )

    def call(
        self,
        action: str,
        *,
        subject: Any = None,
        owner: Any = None,
        fence: Any = None,
        who: str = "a_job",
        op: Any = None,
    ) -> Any:
        with self.w.as_(who, autocommit=True) as c:
            row = c.execute(
                CALL,
                (
                    op or self.id,
                    action,
                    str(subject or self.subject),
                    owner or self.owner,
                    fence or self.fence,
                ),
            ).fetchone()
            assert row is not None
            return str(row[0])

    def users(self) -> list[tuple[Any, ...]]:
        with self.w.root() as c:
            rows = c.execute(
                "SELECT id,status,portal_roles,email,created_by FROM sbam.users WHERE tenant_id=%s AND id<>%s AND NOT ('sbam-admin' = ANY(portal_roles)) ORDER BY id",
                (A, UA),
            ).fetchall()
            return cast(list[tuple[Any, ...]], rows)

    def set(self, sql: str, *args: Any) -> None:
        with self.w.root() as c:
            c.execute(sql, args)

    def prepared(self) -> None:
        self.set(
            "UPDATE sbam.identity_provisioning_operations SET state='PREPARED',checkpoint='PREPARED',idp_subject=%s WHERE id=%s",
            str(self.subject),
            self.id,
        )


def test_mir01_create_then_activate_then_replay(jw: World) -> None:
    op = Op(jw)
    assert op.call("CREATE_INVITED") == "INVITED"
    assert op.users() == [(op.subject, "INVITED", ["sbam-fde"], op.email, str(op.admin))]
    assert op.call("CREATE_INVITED") == "REPLAY"
    op.prepared()
    assert op.call("ACTIVATE") == "ACTIVE" and op.call("ACTIVATE") == "REPLAY"
    assert op.users()[0][1] == "ACTIVE"
    with jw.root() as c:
        actions = [
            r[0]
            for r in c.execute(
                "SELECT action FROM sbam.audit_log WHERE correlation_id=%s ORDER BY at",
                (f"provisioning:{op.id}",),
            ).fetchall()
        ]
    assert actions == ["PROVISIONING_MIRROR_CREATED", "PROVISIONING_MIRROR_ACTIVATED"]


def test_mir02_a_stale_foreign_or_malformed_caller_changes_nothing(jw: World) -> None:
    op = Op(jw)
    refusals: list[dict[str, Any]] = [
        {"owner": uuid.uuid4()},  # not the lease holder
        {"fence": 2},  # a replayed / future fence
        {"op": uuid.uuid4()},  # unknown operation
        {"subject": "not-a-uuid"},
    ]
    for kw in refusals:
        with pytest.raises(psycopg.errors.Error):
            op.call("CREATE_INVITED", **kw)
    op.set(
        "UPDATE sbam.identity_provisioning_operations SET lease_until=now()-interval '1 second' WHERE id=%s",
        op.id,
    )
    with pytest.raises(psycopg.errors.Error):
        op.call("CREATE_INVITED")  # an expired lease on the DATABASE clock
    op.set(
        "UPDATE sbam.identity_provisioning_operations SET lease_until=now()+interval '2 minutes', state='PREPARED', checkpoint='PREPARED', idp_subject=%s WHERE id=%s",
        str(uuid.uuid4()),
        op.id,
    )
    with pytest.raises(psycopg.errors.Error):
        op.call("CREATE_INVITED")  # wrong stage for the action
    with pytest.raises(psycopg.errors.Error):
        op.call("ACTIVATE")  # not the operation's retained subject
    assert op.users() == []


def test_mir03_roles_cannot_be_over_granted_and_the_source_is_rechecked(jw: World) -> None:
    bad = Op(jw, snapshot='{"email":"x-admin@example.test","roles":["sbam-admin"]}')
    with pytest.raises(psycopg.errors.Error):
        bad.call(
            "CREATE_INVITED"
        )  # the snapshot would grant admin: this routine only ever grants sbam-fde
    assert bad.users() == []
    op = Op(jw)
    for sql in (
        "UPDATE sbam.invitations SET state='REVOKED' WHERE id=%s",
        "UPDATE sbam.invitations SET membership=true WHERE id=%s",
        "UPDATE sbam.invitations SET created_by='someone-else' WHERE id=%s",
    ):
        op.set(sql, op.invitation)
        with pytest.raises(psycopg.errors.Error):
            op.call("CREATE_INVITED")
        op.set(
            "UPDATE sbam.invitations SET state='ACCEPTED', membership=false, created_by=%s WHERE id=%s",
            str(op.admin),
            op.invitation,
        )
    op.set(
        "UPDATE sbam.users SET portal_roles=ARRAY['sbam-fde'] WHERE id=%s", op.admin
    )  # the creator lost admin
    with pytest.raises(psycopg.errors.Error):
        op.call("CREATE_INVITED")
    assert [u for u in op.users() if u[4] is not None] == []  # nothing was created by the operation


def test_mir04_an_unrelated_account_is_never_adopted(jw: World) -> None:
    op = Op(jw)
    other = uuid.uuid4()
    op.set(
        "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,row_version) VALUES(%s,%s,%s,%s,ARRAY['sbam-fde'],'ACTIVE',1)",
        other,
        A,
        str(other),
        op.email.upper(),
    )  # the address is already someone else's membership
    with pytest.raises(psycopg.errors.Error):
        op.call("CREATE_INVITED")
    assert [u[0] for u in op.users()] == [other]


def test_mir05_a_refusal_is_decided_by_the_server_not_claimed_by_the_caller(jw: World) -> None:
    op = Op(jw)
    assert op.call("CREATE_INVITED") == "INVITED"
    op.prepared()
    with pytest.raises(psycopg.errors.Error):
        op.call(
            "DEACTIVATE_REFUSED"
        )  # authority is still current: the caller cannot assert otherwise
    op.set(
        "UPDATE sbam.users SET status='DEACTIVATED' WHERE id=%s", op.admin
    )  # the creating admin is deactivated
    with pytest.raises(psycopg.errors.Error):
        op.call("ACTIVATE")  # no activation without current authority
    assert op.call("DEACTIVATE_REFUSED") == "DEACTIVATED"
    with jw.root() as c:
        row = c.execute(
            "SELECT status, idp_sync_pending_at IS NOT NULL, idp_synced_roles FROM sbam.users WHERE id=%s",
            (op.subject,),
        ).fetchone()
        assert row == ("DEACTIVATED", True, ["sbam-fde"])
    assert op.call("DEACTIVATE_REFUSED") == "REPLAY"


def test_mir06_job_has_no_direct_user_writes_and_only_the_job_group_can_execute(jw: World) -> None:
    op = Op(jw)
    with jw.as_("a_job", autocommit=True) as c:
        for sql in (
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,row_version) VALUES(gen_random_uuid(),%s,'x','x@example.test',ARRAY['sbam-admin'],'ACTIVE',1)",
            "UPDATE sbam.users SET portal_roles=ARRAY['sbam-admin']",
            # the operation journal is the JOB's by NAMED columns only: the immutable binding and any delete are not
            "UPDATE sbam.identity_provisioning_operations SET request_snapshot='{}'::json",
            "UPDATE sbam.identity_provisioning_operations SET source_id=gen_random_uuid()",
            "UPDATE sbam.identity_provisioning_operations SET ownership_marker=gen_random_uuid()",
            "UPDATE sbam.identity_provisioning_operations SET created_by='x'",
            "DELETE FROM sbam.identity_provisioning_operations",
            "DELETE FROM sbam.users",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(sql, (A,) if "%s" in sql else None)
    for who in ("a_cmd", "a_read"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            op.call("CREATE_INVITED", who=who)
    assert op.users() == []


def test_mir07_concurrent_creates_of_one_operation_yield_one_row(jw: World) -> None:
    op = Op(jw)
    barrier, out, errors = threading.Barrier(3), [], []

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            out.append(op.call("CREATE_INVITED"))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors, errors
    assert sorted(out) == ["INVITED", "REPLAY", "REPLAY"] and len(op.users()) == 1


def _engine(w: World) -> Any:
    return create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )


def test_mir08_the_routine_is_in_the_drift_registry_and_the_activation_gate_checks_its_grants(
    jw: World,
) -> None:
    from sbam_api.db.routine_registry import routine_drift
    from sbam_api.tenancy.activate_routing import provisioning_authority_problems

    engine = _engine(jw)
    try:
        with engine.begin() as conn:
            assert provisioning_authority_problems(conn) == []
            drift = routine_drift(conn)
            assert "bam_auth.apply_provisioning_mirror_v1" not in " ".join(
                drift.missing + drift.changed + drift.unexpected
            )
        with engine.begin() as conn:  # a COMMAND group that can execute it is reported
            conn.exec_driver_sql(
                f"GRANT EXECUTE ON FUNCTION {MIRROR_SIGNATURE} TO {runtime_group(PrincipalPurpose.COMMAND)}"
            )
            problems = provisioning_authority_problems(conn)
        assert any("only the JOB group may" in p for p in problems), problems
        with engine.begin() as conn:  # PUBLIC is reported; a tampered body is drift
            conn.exec_driver_sql(f"GRANT EXECUTE ON FUNCTION {MIRROR_SIGNATURE} TO PUBLIC")
            assert any("PUBLIC" in p for p in provisioning_authority_problems(conn))
            conn.exec_driver_sql(f"REVOKE EXECUTE ON FUNCTION {MIRROR_SIGNATURE} FROM PUBLIC")
            conn.exec_driver_sql(
                "CREATE OR REPLACE FUNCTION bam_auth.apply_provisioning_mirror_v1(p_operation uuid, p_action text, p_subject text, p_owner uuid, p_fence integer) "
                "RETURNS text LANGUAGE sql AS $$ SELECT 'REPLAY'::text $$"
            )
            assert routine_drift(conn).changed
    finally:
        engine.dispose()


AUTHORIZE = "SELECT bam_auth.apply_provisioning_authorize_v1(%s,%s,%s)"


def _authorize(target: Op, **kw: Any) -> Any:
    with target.w.as_(kw.pop("who", "a_job"), autocommit=True) as c:
        args = (
            kw.get("op", target.id),
            kw.get("owner", target.owner),
            kw.get("fence", target.fence),
        )
        return c.execute(AUTHORIZE, args).fetchone()[0]


def test_mir09_authorize_is_a_read_only_gate_ok_or_revoked_and_faults_are_refused(
    jw: World,
) -> None:
    op = Op(jw)
    assert _authorize(op) == "OK"
    op.set(
        "UPDATE sbam.users SET portal_roles=ARRAY['sbam-fde'] WHERE id=%s", op.admin
    )  # the creator lost admin
    assert (
        _authorize(op) == "REVOKED"
    )  # the server sees the authority gone: the caller may then refuse
    for kw in ({"owner": uuid.uuid4()}, {"fence": 3}, {"op": uuid.uuid4()}):
        with pytest.raises(psycopg.errors.Error):
            _authorize(op, **kw)  # lease faults are never reported as a revocation
    op.set(
        "UPDATE sbam.identity_provisioning_operations SET lease_until=now()-interval '1 second' WHERE id=%s",
        op.id,
    )
    with pytest.raises(psycopg.errors.Error):
        _authorize(op)
    for who in ("a_cmd", "a_read"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _authorize(op, who=who)
    with jw.as_("a_job", autocommit=True) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute(
            "SELECT bam_auth.provisioning_source_ok_v1(%s,%s)", (op.id, A)
        )  # the internal helper: nobody
    assert [u for u in op.users() if u[4] is not None] == []  # nothing created by the operation
