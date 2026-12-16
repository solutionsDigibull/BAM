# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""JOB run lineage (RED candidate): a run tree acts under ONE grant; descendants are registered, bound and re-judged on
EVERY call. Real PostgreSQL, real tenant JOB / COMMAND logins. Covers: happy tree, spawn policy, bearer negatives
(an unrelated or unregistered identity is refused with 0 writes), revocation / archive / lease cascades, replay.
"""

import uuid
from typing import Any

import pytest
from job_permit import permit
from sbam_api.core.job_command import JobRefusedError, JobRunRef, run_job_activity
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_central_authority_postgres import UA, A, World, w
from test_job_command_postgres import _grant, _write, _written, rig  # noqa: F401

pytest_plugins = ("test_project_tenant_root_postgres",)
ROOT = "pipeline-lin"


def _tree(w: World, project: uuid.UUID, tag: str, scope: str = "pipeline") -> str:
    """A root grant for ROOT-<tag> with its ROOT lineage row (scope), as the human start path writes them."""
    run = "run-" + uuid.uuid4().hex[:10]
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.create_job_run_grant_v1(%s,%s,%s,'TENANT_DURABLE',NULL,NULL,3600,%s,%s,%s)",
            (project, f"{ROOT}-{tag}", run, *permit()),
        )
        c.execute(
            "SELECT bam_auth.create_job_root_lineage_v1(%s,%s,%s)", (f"{ROOT}-{tag}", run, scope)
        )
    return run


def _job(checkout: Any, sql: str, **params: Any) -> Any:
    """One routine call on the tenant JOB login; returns the scalar, or 'REFUSED' for the SBAUT refusal."""
    session = checkout.for_tenant(
        A, __import__("sbam_api.tenancy.principal_sessions", fromlist=["x"]).PrincipalPurpose.JOB
    )
    try:
        generation, deployment, until = permit()
        value = session.execute(
            text(sql), {"g": generation, "d": deployment, "u": until, **params}
        ).scalar()
        session.commit()
        return value
    except DBAPIError as exc:
        session.rollback()
        assert "authority refused" in str(exc.orig), exc
        return "REFUSED"
    finally:
        session.close()


REGISTER = "SELECT bam_auth.register_job_child_intent_v1(:pw,:pr,:cw,:cr,:sc,:g,:d,:u)"
BIND = "SELECT bam_auth.bind_job_child_run_v1(:cw,:cr,:g,:d,:u)"


def _act(checkout: Any, wf: str, run: str, marker: str, activity: str = "step") -> str:
    try:
        run_job_activity(
            checkout, JobRunRef(A, wf, run), activity, _write(marker), payload=[marker]
        )
        return "ok"
    except JobRefusedError:
        return "REFUSED"


def test_lin01_a_registered_bound_child_acts_under_the_root_grant_once(rig: Any) -> None:
    w, checkout, project = rig
    run = _tree(w, project, "01")
    parent = f"{ROOT}-01"
    child = "ingest-lin01"
    assert (
        _job(checkout, REGISTER, pw=parent, pr=run, cw=child, cr="c1", sc="ingest_version")
        == "registered"
    )
    assert (
        _job(checkout, REGISTER, pw=parent, pr=run, cw=child, cr="c1", sc="ingest_version")
        == "replay"
    )  # idempotent
    # intent alone grants NOTHING: no business mutation until the actual run id is bound
    assert _act(checkout, child, "c1", "lin01-pre") == "REFUSED" and _written(w, "lin01-pre") == 0
    assert _job(checkout, BIND, cw=child, cr="c1") == "bound"
    assert _job(checkout, BIND, cw=child, cr="c1") == "replay"
    assert _act(checkout, child, "c1", "lin01-a") == "ok" and _written(w, "lin01-a") == 1
    assert (
        _act(checkout, child, "c1", "lin01-a") == "ok" and _written(w, "lin01-a") == 1
    )  # journal slot: a REPLAY
    with w.root() as c:
        ids = [
            r[0]
            for r in c.execute(
                "SELECT o.activity_id FROM sbam.job_operations o JOIN sbam.job_run_grants g ON g.id=o.grant_id WHERE g.temporal_run_id=%s",
                (run,),
            )
        ]
    assert ids == [
        f"{child}:c1:step"
    ]  # a descendant's activity id is namespaced by its own identity
    assert (
        _act(checkout, parent, run, "lin01-root") == "ok"
    )  # the root still works under its own identity


def test_lin02_bearer_negatives_unregistered_or_foreign_identities_write_nothing(rig: Any) -> None:
    w, checkout, project = rig
    run_a, run_b = _tree(w, project, "02a"), _tree(w, project, "02b")
    # an unrelated workflow/run presenting no registration: refused, 0 writes
    assert (
        _act(checkout, "stranger-wf", "r1", "lin02-stranger") == "REFUSED"
        and _written(w, "lin02-stranger") == 0
    )
    # tree A registers + binds a child; tree B cannot claim that deterministic workflow id
    assert (
        _job(
            checkout,
            REGISTER,
            pw=f"{ROOT}-02a",
            pr=run_a,
            cw="ingest-lin02",
            cr="c1",
            sc="ingest_version",
        )
        == "registered"
    )
    assert (
        _job(
            checkout,
            REGISTER,
            pw=f"{ROOT}-02b",
            pr=run_b,
            cw="ingest-lin02",
            cr="c1",
            sc="ingest_version",
        )
        == "REFUSED"
    )
    # a workflow id nobody registered cannot be bound, whatever run id it presents
    assert _job(checkout, BIND, cw="ingest-unregistered", cr="x1") == "REFUSED"
    # a bound run id is bound to ITS workflow id: the same run id under another workflow acts as nothing
    assert (
        _job(checkout, BIND, cw="ingest-lin02", cr="fabricated") == "REFUSED"
    )  # not the run id the parent authorized
    assert _job(checkout, BIND, cw="ingest-lin02", cr="c1") == "bound"
    assert (
        _act(checkout, "ingest-other", "c1", "lin02-wrongwf") == "REFUSED"
        and _written(w, "lin02-wrongwf") == 0
    )
    # a parent identity that is not a registered member (guessed run id) registers nothing
    assert (
        _job(
            checkout,
            REGISTER,
            pw=f"{ROOT}-02a",
            pr="guessed-run",
            cw="ingest-lin02x",
            cr="c1",
            sc="ingest_version",
        )
        == "REFUSED"
    )


def test_lin03_membership_alone_never_authorizes_a_child_spawn_policy(rig: Any) -> None:
    w, checkout, project = rig
    run = _tree(w, project, "03")
    parent = f"{ROOT}-03"
    assert (
        _job(checkout, REGISTER, pw=parent, pr=run, cw="x-lin03a", cr="c1", sc="master_document")
        == "REFUSED"
    )  # not pipeline's child
    assert (
        _job(checkout, REGISTER, pw=parent, pr=run, cw="x-lin03b", cr="c1", sc="arbitrary_scope")
        == "REFUSED"
    )
    assert (
        _job(checkout, REGISTER, pw=parent, pr=run, cw="sub-lin03", cr="c1", sc="sub_skill_build")
        == "registered"
    )
    assert _job(checkout, BIND, cw="sub-lin03", cr="c1") == "bound"
    # the child itself holds no spawn authority (no policy row for its scope): its own children are refused
    assert (
        _job(
            checkout,
            REGISTER,
            pw="sub-lin03",
            pr="c1",
            cw="grandchild-lin03",
            cr="c1",
            sc="ingest_version",
        )
        == "REFUSED"
    )
    # scope on the ROOT row is what authorizes: a masters_scan root cannot spawn pipeline children
    mrun = _tree(w, project, "03m", scope="masters_scan")
    assert (
        _job(
            checkout,
            REGISTER,
            pw=f"{ROOT}-03m",
            pr=mrun,
            cw="sub-lin03m",
            cr="c1",
            sc="sub_skill_build",
        )
        == "REFUSED"
    )
    assert (
        _job(
            checkout,
            REGISTER,
            pw=f"{ROOT}-03m",
            pr=mrun,
            cw="md-lin03m",
            cr="c1",
            sc="master_document",
        )
        == "registered"
    )


def test_lin04_revocation_and_project_archive_cascade_to_every_descendant(rig: Any) -> None:
    w, checkout, project = rig
    run = _tree(w, project, "04")
    parent = f"{ROOT}-04"
    assert (
        _job(checkout, REGISTER, pw=parent, pr=run, cw="ingest-lin04", cr="c1", sc="ingest_version")
        == "registered"
    )
    assert _job(checkout, BIND, cw="ingest-lin04", cr="c1") == "bound"
    assert _act(checkout, "ingest-lin04", "c1", "lin04-before") == "ok"
    assert (
        _job(
            checkout, REGISTER, pw=parent, pr=run, cw="ingest-lin04b", cr="c1", sc="ingest_version"
        )
        == "registered"
    )  # intent, unbound
    with w.as_("a_cmd", autocommit=True) as c:  # cancel the ROOT run
        assert (
            c.execute(
                "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')", (project, parent, run)
            ).fetchone()[0]
            == 1
        )
    assert (
        _act(checkout, "ingest-lin04", "c1", "lin04-after") == "REFUSED"
        and _written(w, "lin04-after") == 0
    )
    assert (
        _job(checkout, BIND, cw="ingest-lin04b", cr="c2") == "REFUSED"
    )  # a revoked tree binds nothing
    assert (
        _job(
            checkout, REGISTER, pw=parent, pr=run, cw="ingest-lin04c", cr="c1", sc="ingest_version"
        )
        == "REFUSED"
    )
    # project archive: a second, live tree stops at once
    run2 = _tree(w, project, "04b")
    assert (
        _job(
            checkout,
            REGISTER,
            pw=f"{ROOT}-04b",
            pr=run2,
            cw="ingest-lin04d",
            cr="c1",
            sc="ingest_version",
        )
        == "registered"
    )
    assert _job(checkout, BIND, cw="ingest-lin04d", cr="c1") == "bound"
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (project,))
    assert (
        _act(checkout, "ingest-lin04d", "c1", "lin04-archived") == "REFUSED"
        and _written(w, "lin04-archived") == 0
    )
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ACTIVE' WHERE id=%s", (project,))


def test_lin05_a_descendant_cannot_outlive_its_grant_lease(rig: Any) -> None:
    w, checkout, project = rig
    run = _tree(w, project, "05")
    parent = f"{ROOT}-05"
    assert (
        _job(checkout, REGISTER, pw=parent, pr=run, cw="ingest-lin05", cr="c1", sc="ingest_version")
        == "registered"
    )
    assert _job(checkout, BIND, cw="ingest-lin05", cr="c1") == "bound"
    assert _act(checkout, "ingest-lin05", "c1", "lin05-live") == "ok"
    with (
        w.root() as c
    ):  # the grant's lease passes: the whole tree stops (no extension through the child)
        c.execute(
            "UPDATE sbam.job_run_grants SET started_at=now()-interval '3 hours', lease_until=now()-interval '1 second', max_until=now()-interval '1 second' WHERE temporal_run_id=%s",
            (run,),
        )
    assert (
        _act(checkout, "ingest-lin05", "c1", "lin05-expired") == "REFUSED"
        and _written(w, "lin05-expired") == 0
    )
    assert _job(checkout, BIND, cw="ingest-lin05", cr="c2") == "REFUSED"


def test_lin06_only_the_command_login_writes_root_lineage_and_job_cannot(rig: Any) -> None:
    w, checkout, project = rig
    run = "run-" + uuid.uuid4().hex[:10]
    _grant(w, project, run)  # a grant WITHOUT a root lineage row can spawn nothing
    assert (
        _job(
            checkout,
            REGISTER,
            pw="masters-scan-test",
            pr=run,
            cw="ingest-lin06",
            cr="c1",
            sc="ingest_version",
        )
        == "REFUSED"
    )
    session = checkout.for_tenant(
        A, __import__("sbam_api.tenancy.principal_sessions", fromlist=["x"]).PrincipalPurpose.JOB
    )
    with pytest.raises(
        DBAPIError, match="permission denied"
    ):  # JOB has no EXECUTE on the root writer
        session.execute(
            text("SELECT bam_auth.create_job_root_lineage_v1('masters-scan-test',:r,'pipeline')"),
            {"r": run},
        )
    session.rollback()
    session.close()
