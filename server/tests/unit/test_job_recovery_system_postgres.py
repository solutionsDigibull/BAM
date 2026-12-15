# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""Recovery-generation fence + system-start grants for jobs (RED-approved shape), real PostgreSQL, real JOB / COMMAND logins.
Covers: mint positive + replay + audit, bounded negatives, no re-mint of a revoked / differing / user-attributed run, privilege
(EXECUTE JOB-only, owner has NO UPDATE on the recovery stamp), the fence (stale generation, changed deployment, NULL legacy stamp,
descendant of a stale root, generation bump mid-run => refused with 0 writes), cross-tenant, concurrency, missing / stale permit.
"""

import json
import os
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from job_permit import DEPLOYMENT, GENERATION, permit
from sbam_api.core import job_command
from sbam_api.core.job_command import JobRefusedError, JobRunRef, recovery_args, run_job_activity
from sbam_api.identity.joined_runtime import IsolatedRecoveryFence
from sbam_api.identity.production_boundary import FileLeaseRecoveryFence
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_central_authority_postgres import A, B, World, w
from test_job_command_postgres import _write, _written, rig  # noqa: F401
from test_job_lineage_postgres import REGISTER, ROOT, _act, _job, _tree

pytest_plugins = ("test_project_tenant_root_postgres",)
MINT = "SELECT bam_auth.mint_system_job_grant_v1(:sc,:pj,:wf,:run,:mx,:g,:d,:u)"


def _mint(
    checkout: Any,
    *,
    sc: str = "ingest_version",
    pj: Any = None,
    wf: str,
    run: str,
    mx: int = 3600,
    g: int | None = None,
    d: str | None = None,
    u: datetime | None = None,
) -> Any:
    gen, dep, until = permit()
    session = checkout.for_tenant(A, PrincipalPurpose.JOB)
    try:
        value = session.execute(
            text(MINT),
            {
                "sc": sc,
                "pj": pj,
                "wf": wf,
                "run": run,
                "mx": mx,
                "g": gen if g is None else g,
                "d": d or dep,
                "u": u or until,
            },
        ).scalar()
        session.commit()
        return value
    except DBAPIError as exc:
        session.rollback()
        assert "authority refused" in str(exc.orig), exc
        return "REFUSED"
    finally:
        session.close()


def _count(w: World, sql: str, *p: Any) -> int:
    with w.root() as c:
        return int(c.execute(sql, p).fetchone()[0])


def test_rec01_a_system_mint_writes_one_durable_grant_one_root_row_and_one_audit_and_replays(
    rig: Any,
) -> None:
    w, checkout, project = rig
    wf, run = "ingest-rec01", "run-rec01"
    gid = _mint(checkout, pj=project, wf=wf, run=run)
    assert gid != "REFUSED"
    assert _mint(checkout, pj=project, wf=wf, run=run) == gid  # idempotent: the same grant
    assert (
        _count(
            w,
            "SELECT count(*) FROM sbam.job_run_grants WHERE id=%s AND authority_class='TENANT_DURABLE' AND origin_user_id IS NULL AND recovery_generation=%s AND deployment_id=%s",
            gid,
            GENERATION,
            DEPLOYMENT,
        )
        == 1
    )
    assert (
        _count(
            w,
            "SELECT count(*) FROM sbam.job_run_lineage WHERE grant_id=%s AND operation_scope='ingest_version' AND state='BOUND' AND parent_workflow_id IS NULL",
            gid,
        )
        == 1
    )
    assert (
        _count(
            w,
            "SELECT count(*) FROM sbam.audit_log WHERE action='JOB_SYSTEM_GRANT_MINTED' AND entity_id=%s",
            str(gid),
        )
        == 1
    )
    assert (
        _act(checkout, wf, run, "rec01-write") == "ok" and _written(w, "rec01-write") == 1
    )  # and it acts under it


def test_rec02_bounded_negatives_mint_nothing(rig: Any) -> None:
    w, checkout, project = rig
    before = _count(w, "SELECT count(*) FROM sbam.job_run_grants")
    n = 0

    def refused(**kw: Any) -> None:
        nonlocal n
        n += 1
        assert _mint(checkout, wf=f"neg-{n}", run="r", **kw) == "REFUSED", kw

    refused(sc="nope", pj=project)  # unknown scope
    refused(sc="pipeline", pj=project)  # a user-attributed scope is not in the catalog
    refused(sc="ingest_version", pj=project, mx=21601)  # over the scope maximum
    refused(sc="ingest_version", pj=None)  # project required
    refused(sc="start_waiting", pj=project)  # tenant scope must not carry a project
    refused(sc="ingest_version", pj=uuid.uuid4())  # a project of no tenant
    refused(
        sc="ingest_version", pj=project, u=datetime.now(UTC) - timedelta(seconds=1)
    )  # expired permit
    refused(
        sc="ingest_version", pj=project, u=datetime.now(UTC) + timedelta(minutes=5)
    )  # far-future permit (RF3)
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (project,))
    refused(sc="ingest_version", pj=project)
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ACTIVE' WHERE id=%s", (project,))
        c.execute("UPDATE sbam.tenants SET status='SUSPENDED' WHERE id=%s", (A,))
    refused(sc="start_waiting", pj=None)
    with w.root() as c:
        c.execute("UPDATE sbam.tenants SET status='ACTIVE' WHERE id=%s", (A,))
    assert _count(w, "SELECT count(*) FROM sbam.job_run_grants") == before


def test_rec03_a_revoked_or_differing_existing_run_is_never_re_minted_as_durable(rig: Any) -> None:
    w, checkout, project = rig
    gid = _mint(checkout, pj=project, wf="ingest-rec03", run="r1")
    for kwargs in (
        dict(g=GENERATION + 1),
        dict(d="other-deployment"),
    ):  # same identity, different stamp
        assert _mint(checkout, pj=project, wf="ingest-rec03", run="r1", **kwargs) == "REFUSED"
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')",
            (project, "ingest-rec03", "r1"),
        )
    assert (
        _mint(checkout, pj=project, wf="ingest-rec03", run="r1") == "REFUSED"
    )  # revoked: no re-mint (no laundering)
    # a USER_ATTRIBUTED run (planted as the human start would) cannot be taken over by a system mint of the same identity
    with w.root() as c:
        c.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) VALUES(%s,%s,%s,'{sbam-admin}','ACTIVE',1) ON CONFLICT DO NOTHING",
            (uuid.UUID(int=77), A, "u77"),
        )
        c.execute(
            "INSERT INTO sbam.job_run_grants(id,tenant_id,project_id,temporal_workflow_id,temporal_run_id,authority_class,origin_user_id,started_at,lease_until,max_until,revision,recovery_generation,deployment_id,row_version) "
            "VALUES(gen_random_uuid(),%s,%s,'ingest-rec03u','r1','USER_ATTRIBUTED',%s,now(),now()+interval '1 hour',now()+interval '2 hours',1,%s,%s,1)",
            (A, project, uuid.UUID(int=77), GENERATION, DEPLOYMENT),
        )
    assert _mint(checkout, pj=project, wf="ingest-rec03u", run="r1") == "REFUSED"
    assert gid != "REFUSED"


def test_rec04_privileges_execute_is_job_only_and_the_owner_cannot_update_the_recovery_stamp(
    rig: Any,
) -> None:
    w, _checkout, project = rig
    gen, dep, until = permit()
    args = ("ingest_version", project, "ingest-rec04", "r1", 3600, gen, dep, until)
    with (
        w.as_("a_cmd") as c,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):  # the COMMAND group
        c.execute("SELECT bam_auth.mint_system_job_grant_v1(%s,%s,%s,%s,%s,%s,%s,%s)", args)
    with w.root() as c:
        assert (
            c.execute(
                "SELECT has_function_privilege('public','bam_auth.mint_system_job_grant_v1(text,uuid,text,text,integer,bigint,text,timestamptz)','EXECUTE')"
            ).fetchone()[0]
            is False
        )
        for column, expected in (
            ("recovery_generation", False),
            ("deployment_id", False),
            ("authority_class", False),
            ("origin_user_id", False),
            ("temporal_workflow_id", False),
            ("lease_until", True),
            ("revoked_at", True),
        ):
            assert (
                c.execute(
                    "SELECT has_column_privilege('bam_auth_owner','sbam.job_run_grants',%s,'UPDATE')",
                    (column,),
                ).fetchone()[0]
                is expected
            ), column
        assert (
            c.execute(
                "SELECT has_table_privilege('bam_auth_owner','sbam.job_system_scopes','INSERT')"
            ).fetchone()[0]
            is False
        )  # catalog: SELECT only


def test_rec05_the_fence_refuses_stale_generation_changed_deployment_and_legacy_unstamped_grants(
    rig: Any,
) -> None:
    w, checkout, project = rig
    run = _tree(w, project, "rec05")
    parent = f"{ROOT}-rec05"
    assert _act(checkout, parent, run, "rec05-ok") == "ok"
    for fence, label in (
        (IsolatedRecoveryFence(generation=2, lifetime=timedelta(seconds=25)), "stale-gen"),
        (
            IsolatedRecoveryFence(
                deployment_id="restored-elsewhere", lifetime=timedelta(seconds=25)
            ),
            "deployment",
        ),
    ):
        job_command.set_recovery_fence(fence)
        assert (
            _act(checkout, parent, run, f"rec05-{label}") == "REFUSED"
            and _written(w, f"rec05-{label}") == 0
        )
    job_command.set_recovery_fence(IsolatedRecoveryFence(lifetime=timedelta(seconds=25)))
    assert (
        _act(checkout, parent, run, "rec05-back", "back") == "ok"
    )  # the matching generation works again
    # a grant minted before the fence existed (NULL stamp) is dead
    with w.root() as c:
        c.execute(
            "UPDATE sbam.job_run_grants SET recovery_generation=NULL, deployment_id=NULL WHERE temporal_run_id=%s",
            (run,),
        )
    assert (
        _act(checkout, parent, run, "rec05-legacy") == "REFUSED"
        and _written(w, "rec05-legacy") == 0
    )


def test_rec06_a_descendant_of_a_stale_root_and_a_generation_bump_mid_run_write_nothing(
    rig: Any,
) -> None:
    w, checkout, project = rig
    run = _tree(w, project, "rec06")
    parent = f"{ROOT}-rec06"
    assert (
        _job(checkout, REGISTER, pw=parent, pr=run, cw="ingest-rec06", cr="c1", sc="ingest_version")
        == "registered"
    )
    assert (
        _job(
            checkout,
            "SELECT bam_auth.bind_job_child_run_v1(:cw,:cr,:g,:d,:u)",
            cw="ingest-rec06",
            cr="c1",
        )
        == "bound"
    )
    assert _act(checkout, "ingest-rec06", "c1", "rec06-before") == "ok"
    job_command.set_recovery_fence(
        IsolatedRecoveryFence(generation=GENERATION + 1, lifetime=timedelta(seconds=25))
    )  # a restore bumped the generation
    assert (
        _act(checkout, "ingest-rec06", "c1", "rec06-after") == "REFUSED"
        and _written(w, "rec06-after") == 0
    )  # the descendant is fenced by the ROOT's stamp
    assert _act(checkout, parent, run, "rec06-root") == "REFUSED" and _written(w, "rec06-root") == 0
    # new registrations / binds under the stale root are refused too
    assert (
        _job(
            checkout,
            REGISTER,
            pw=parent,
            pr=run,
            cw="ingest-rec06b",
            cr="c1",
            sc="ingest_version",
            g=GENERATION + 1,
        )
        == "REFUSED"
    )
    assert (
        _job(
            checkout,
            "SELECT bam_auth.bind_job_child_run_v1(:cw,:cr,:g,:d,:u)",
            cw="ingest-rec06",
            cr="c1",
            g=GENERATION + 1,
        )
        == "REFUSED"
    )


def test_rec07_cross_tenant_mint_and_capture_are_refused(rig: Any) -> None:
    w, checkout, project = rig
    other_project = uuid.uuid4()
    with w.root() as c:
        c.execute(
            "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES(%s,'B','ACTIVE',1) ON CONFLICT DO NOTHING",
            (B,),
        )
        c.execute(
            "INSERT INTO sbam.projects(id,tenant_id,name,status,state,row_version) VALUES(%s,%s,'PB','ACTIVE','IDLE',1)",
            (other_project, B),
        )
    assert (
        _mint(checkout, pj=other_project, wf="ingest-rec07", run="r1") == "REFUSED"
    )  # tenant A's login, tenant B's project
    assert (
        _count(
            w, "SELECT count(*) FROM sbam.job_run_grants WHERE temporal_workflow_id='ingest-rec07'"
        )
        == 0
    )
    gid = _mint(checkout, pj=project, wf="ingest-rec07a", run="r1")
    assert gid != "REFUSED"
    # the grant belongs to A: the identity presented under another tenant's name resolves to nothing (tenant is the login's)
    assert (
        _count(w, "SELECT count(*) FROM sbam.job_run_grants WHERE id=%s AND tenant_id=%s", gid, A)
        == 1
    )


def test_rec08_parallel_identical_mints_make_one_grant_and_one_audit(rig: Any) -> None:
    w, checkout, project = rig
    results: list[Any] = []

    def one() -> None:
        results.append(_mint(checkout, pj=project, wf="ingest-rec08", run="r1"))

    threads = [threading.Thread(target=one) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(90)
    assert len(results) == 4 and len(set(results)) == 1 and results[0] != "REFUSED", results
    assert (
        _count(
            w, "SELECT count(*) FROM sbam.job_run_grants WHERE temporal_workflow_id='ingest-rec08'"
        )
        == 1
    )
    assert (
        _count(
            w,
            "SELECT count(*) FROM sbam.audit_log WHERE action='JOB_SYSTEM_GRANT_MINTED' AND entity_id=%s",
            str(results[0]),
        )
        == 1
    )


def test_rec09_a_missing_or_stale_permit_refuses_every_job_call(rig: Any, tmp_path: Path) -> None:
    w, checkout, project = rig
    run = _tree(w, project, "rec09")
    parent = f"{ROOT}-rec09"
    job_command.set_recovery_fence(None)  # no fence wired: fail closed
    assert (
        _act(checkout, parent, run, "rec09-nofence") == "REFUSED"
        and _written(w, "rec09-nofence") == 0
    )
    with pytest.raises(JobRefusedError):
        recovery_args(A, "x")
    lease = tmp_path / "lease.json"
    lease.write_text(
        json.dumps(
            {
                "deployment_id": DEPLOYMENT,
                "generation": GENERATION,
                "valid_until": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
            }
        )
    )
    os.chmod(lease, 0o600)
    job_command.set_recovery_fence(FileLeaseRecoveryFence(lease))
    assert (
        _act(checkout, parent, run, "rec09-stale") == "REFUSED" and _written(w, "rec09-stale") == 0
    )  # expired lease file
    lease.write_text(
        json.dumps(
            {
                "deployment_id": DEPLOYMENT,
                "generation": GENERATION,
                "valid_until": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            }
        )
    )
    os.chmod(lease, 0o666)  # noqa: S103 - group/world writable on purpose: the fence refuses it
    assert _act(checkout, parent, run, "rec09-perm") == "REFUSED" and _written(w, "rec09-perm") == 0
    os.chmod(lease, 0o600)  # a valid owner-only lease (capped to 30 s by the fence) works
    assert _act(checkout, parent, run, "rec09-ok", "ok") == "ok" and _written(w, "rec09-ok") == 1
