# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""RED review pack: tenant-scope JOB run grants (migration 0110, `auth_job_sql` create/capture/renew/revoke).
A NULL project is allowed only for TENANT_DURABLE and USER_ATTRIBUTED; SESSION_BOUND still refuses it; capture skips the
project lock and, for USER_ATTRIBUTED, requires the origin to be an ACTIVE sbam-admin; revocation and tenant state still
fence the run."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from job_permit import permit
from sbam_api.core.job_command import JobRefusedError, JobRunRef, run_job_activity
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_api.tenancy.provisioning import (
    install_credential_c0,
    install_job_authority,
    provision_principal,
)
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_central_authority_postgres import SUB_A, UA, A, World, w
from test_job_command_postgres import Checkout, _write, _written
from test_project_tenant_root_postgres import migrate

pytest_plugins = ("test_project_tenant_root_postgres",)
WF = "masters-scan-tenant"
CREATE = "SELECT bam_auth.create_job_run_grant_v1(%s,%s,%s,%s,%s,%s,3600,%s,%s,%s)"


@pytest.fixture
def rig(w: World):  # type: ignore[no-untyped-def]
    engine = create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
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
        install_credential_c0(conn)
        install_job_authority(conn)
    w.logins["a_job"] = binding.login
    engine.dispose()
    assert (
        w.admit("a_cmd", SUB_A, UA, "sid-ts")[0] == "ALLOW"
    )  # registers the principal and the tenant binding of UA
    with w.root() as c:
        c.execute("UPDATE sbam.users SET portal_roles=ARRAY['sbam-admin'] WHERE id=%s", (UA,))
    checkout = Checkout(w, binding)
    yield w, checkout
    checkout.engine.dispose()


def _create(w: World, run: str, cls: str, origin: Any = None, project: Any = None) -> Any:
    with w.as_("a_cmd", autocommit=True) as c:
        return c.execute(CREATE, (project, WF, run, cls, origin, None, *permit())).fetchone()[0]


def _ref(run: str) -> JobRunRef:
    return JobRunRef(A, WF, run)


def test_ts01_tenant_scope_grants_exist_for_both_classes_and_a_run_commits_under_them(
    rig: Any,
) -> None:
    w, checkout = rig
    for cls, origin in (("TENANT_DURABLE", None), ("USER_ATTRIBUTED", UA)):
        run = f"run-{cls[:4]}-{uuid.uuid4().hex[:8]}"
        gid = _create(w, run, cls, origin)
        assert (
            gid is not None and _create(w, run, cls, origin) == gid
        )  # idempotent: the same start twice
        with w.root() as c:
            assert c.execute(
                "SELECT project_id, authority_class FROM sbam.job_run_grants WHERE id=%s", (gid,)
            ).fetchone() == (None, cls)
        done = run_job_activity(checkout, _ref(run), "scan", _write("t-" + run), payload=[])
        assert done.replayed is False and _written(w, "t-" + run) == 1


def test_ts02_session_bound_without_a_project_is_refused_by_the_routine_and_by_the_table(
    rig: Any,
) -> None:
    w, _ = rig
    with pytest.raises(psycopg.errors.Error):
        with w.as_("a_cmd", autocommit=True) as c:
            c.execute(
                "SELECT bam_auth.create_job_run_grant_v1(NULL,%s,%s,'SESSION_BOUND',%s,%s,3600,%s,%s,%s)",
                (WF, "run-sb", UA, uuid.uuid4(), *permit()),
            )
    with pytest.raises(psycopg.errors.CheckViolation):  # and the owner cannot plant one either
        with w.root() as c:
            c.execute(
                "INSERT INTO sbam.job_run_grants(id,tenant_id,project_id,temporal_workflow_id,temporal_run_id,authority_class,origin_user_id,origin_admission_id,started_at,lease_until,max_until,revision,row_version) "
                "VALUES(gen_random_uuid(),%s,NULL,%s,'run-sb2','SESSION_BOUND',%s,gen_random_uuid(),now(),now()+interval '1 hour',now()+interval '2 hours',1,1)",
                (A, WF, UA),
            )


def test_ts03_a_tenant_scope_user_attributed_run_needs_a_tenant_admin_origin_at_create_and_at_every_capture(
    rig: Any,
) -> None:
    w, checkout = rig
    with w.root() as c:
        c.execute("UPDATE sbam.users SET portal_roles=ARRAY['sbam-fde'] WHERE id=%s", (UA,))
    with pytest.raises(psycopg.errors.Error):
        _create(
            w, "run-fde", "USER_ATTRIBUTED", UA
        )  # a project member is not enough without a project
    with w.root() as c:
        c.execute("UPDATE sbam.users SET portal_roles=ARRAY['sbam-admin'] WHERE id=%s", (UA,))
    run = "run-adm-" + uuid.uuid4().hex[:8]
    _create(w, run, "USER_ATTRIBUTED", UA)
    assert run_job_activity(checkout, _ref(run), "scan", _write("a1"), payload=[]).replayed is False
    with (
        w.root() as c
    ):  # the admin was demoted after the upload was accepted: the next activity is refused
        c.execute("UPDATE sbam.users SET portal_roles=ARRAY['sbam-fde'] WHERE id=%s", (UA,))
    ran: list[int] = []
    with pytest.raises(JobRefusedError):
        run_job_activity(checkout, _ref(run), "write", lambda s: ran.append(1), payload=[])
    assert ran == [] and _written(w, "a1") == 1
    with w.root() as c:
        c.execute("UPDATE sbam.users SET portal_roles=ARRAY['sbam-admin'] WHERE id=%s", (UA,))
        c.execute("UPDATE sbam.users SET status='DEACTIVATED' WHERE id=%s", (UA,))
    with pytest.raises(JobRefusedError):  # a disabled origin is refused too
        run_job_activity(checkout, _ref(run), "write", lambda s: ran.append(1), payload=[])
    assert ran == []


def test_ts04_a_suspended_tenant_refuses_a_tenant_scope_run_and_revocation_works_with_a_null_project(
    rig: Any,
) -> None:
    w, checkout = rig
    run, other = "run-s-" + uuid.uuid4().hex[:8], "run-r-" + uuid.uuid4().hex[:8]
    _create(w, run, "TENANT_DURABLE")
    _create(w, other, "TENANT_DURABLE")
    with w.as_("a_cmd", autocommit=True) as c:
        assert c.execute(
            "SELECT bam_auth.revoke_job_run_v1(NULL,%s,%s,'cancelled')", (WF, other)
        ).fetchone() == (1,)
        assert c.execute(
            "SELECT bam_auth.revoke_job_run_v1(NULL,%s,%s,'cancelled')", (WF, other)
        ).fetchone() == (
            0,
        )  # idempotent
    with pytest.raises(JobRefusedError):
        run_job_activity(checkout, _ref(other), "scan", _write("r1"), payload=[])
    with w.root() as c:
        c.execute("UPDATE sbam.tenants SET status='SUSPENDED' WHERE id=%s", (A,))
    with pytest.raises(JobRefusedError):
        run_job_activity(checkout, _ref(run), "scan", _write("r2"), payload=[])
    assert _written(w, "r1") == _written(w, "r2") == 0


def test_ts05_renewal_works_for_a_tenant_scope_run_and_only_while_it_is_live(rig: Any) -> None:
    w, _ = rig
    run = "run-n-" + uuid.uuid4().hex[:8]
    _create(w, run, "TENANT_DURABLE")
    with w.as_("a_job", autocommit=True) as c:
        assert (
            c.execute("SELECT bam_auth.renew_job_run_v1(%s,%s,600)", (WF, run)).fetchone()[0]
            is not None
        )
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute("SELECT bam_auth.revoke_job_run_v1(NULL,%s,%s,'cancelled')", (WF, run))
    with pytest.raises(psycopg.errors.Error):
        with w.as_("a_job", autocommit=True) as c:
            c.execute("SELECT bam_auth.renew_job_run_v1(%s,%s,600)", (WF, run))


def test_ts06_project_scoped_runs_keep_their_exact_behaviour(rig: Any) -> None:
    w, checkout = rig
    project = uuid.uuid4()
    with w.root() as c:
        c.execute(
            "INSERT INTO sbam.projects(id,tenant_id,name,status,state,row_version) VALUES(%s,%s,'P','ACTIVE','IDLE',1)",
            (project, A),
        )
    run = "run-p-" + uuid.uuid4().hex[:8]
    _create(w, run, "TENANT_DURABLE", None, project)
    assert run_job_activity(checkout, _ref(run), "scan", _write("p0"), payload=[]).replayed is False
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (project,))
    with pytest.raises(JobRefusedError):
        run_job_activity(
            checkout, _ref(run), "next", _write("p1"), payload=[]
        )  # the project fence still applies
    with pytest.raises(psycopg.errors.Error):  # and a missing / archived project cannot get a grant
        _create(w, "run-p2", "TENANT_DURABLE", None, uuid.uuid4())


def test_ts07_the_migration_downgrade_is_refused_while_tenant_scope_grants_exist(rig: Any) -> None:
    w, _ = rig
    _create(w, "run-m-" + uuid.uuid4().hex[:8], "TENANT_DURABLE")
    with pytest.raises(Exception, match=r"tenant-scope job run grants exist"):
        migrate(w.db, "downgrade", "0110_email_account_approval")
    with w.root() as c:
        c.execute("DELETE FROM sbam.job_operations")
        c.execute("DELETE FROM sbam.job_run_grants")
    migrate(w.db, "downgrade", "0110_email_account_approval")
    migrate(w.db, "upgrade", "head")
