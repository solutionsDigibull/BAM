# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""`run_job_activity` on real PostgreSQL as a real tenant JOB login: C0 'job', capture under the run grant, the journal
slot, one commit. The run's authority, not a session: revocation, tenant suspension, replay, conflict, rollback.
"""

import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from job_permit import permit
from sbam_api.audit.repository import record
from sbam_api.core.job_command import (
    JobRefusedError,
    JobRunRef,
    assert_job_run_live,
    run_job_activity,
)
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_api.tenancy.provisioning import (
    install_credential_c0,
    install_job_authority,
    provision_principal,
)
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from test_central_authority_postgres import UA, A, World, w

pytest_plugins = ("test_project_tenant_root_postgres",)
WF = "masters-scan-test"


class Checkout:
    """`RoutedSessions.for_tenant` for the test: a Session on the tenant's JOB login carrying its binding."""

    def __init__(self, world: World, binding: Any) -> None:
        url = make_url(world.db).set(drivername="postgresql+psycopg", username=binding.login)
        self.engine = create_engine(url, poolclass=NullPool)
        self.binding = binding

    def for_tenant(self, tenant: uuid.UUID, purpose: PrincipalPurpose) -> Session:
        assert tenant == A and purpose is PrincipalPurpose.JOB
        session = sessionmaker(self.engine, expire_on_commit=False)()
        session.info["fixed_principal_binding"] = self.binding
        return session

    def __call__(self, **local_kw: Any) -> Session:
        """`RoutedSessions.__call__` for the test: this rig is always tenant `A`/JOB (never request-
        routed), so there is no ambient context to resolve - just the one binding `for_tenant` already
        asserts. Used by `run_fenced`'s `on_replay` branch (a plain read session for a rerun)."""
        return self.for_tenant(A, PrincipalPurpose.JOB)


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
        install_credential_c0(conn)  # the C0 dependency grants (and the COMMAND proof) come first
        install_job_authority(conn)
    w.logins["a_job"] = binding.login  # the world's teardown drops it
    engine.dispose()
    project = uuid.uuid4()
    with w.root() as c:
        c.execute(
            "INSERT INTO sbam.projects(id,tenant_id,name,status,state,row_version) VALUES(%s,%s,'P','ACTIVE','IDLE',1)",
            (project, A),
        )
    checkout = Checkout(w, binding)
    yield w, checkout, project
    checkout.engine.dispose()


def _grant(w: World, project: uuid.UUID, run: str) -> None:
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.create_job_run_grant_v1(%s,%s,%s,'TENANT_DURABLE',NULL,NULL,3600,%s,%s,%s)",
            (project, WF, run, *permit()),
        )


def _ref(run: str) -> JobRunRef:
    return JobRunRef(A, WF, run)


def _write(marker: str) -> Callable[[Session], str]:
    def business(session: Session) -> str:
        record(
            session,
            tenant_id=A,
            actor_id="job",
            action="JOB_TEST_WRITE",
            entity_type="t",
            entity_id=marker,
            correlation_id=marker,
        )
        return marker

    return business


def _written(w: World, marker: str) -> int:
    with w.root() as c:
        row = c.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action='JOB_TEST_WRITE' AND entity_id=%s",
            (marker,),
        ).fetchone()
        assert row is not None
        return int(row[0])


def test_jc01_the_activity_commits_once_under_the_run_grant_and_a_retry_is_a_replay(
    rig: Any,
) -> None:
    w, checkout, project = rig
    run = "run-" + uuid.uuid4().hex[:10]
    _grant(w, project, run)
    ran: list[int] = []

    def business(session: Session) -> str:
        ran.append(1)
        return _write("m1")(session)

    first = run_job_activity(checkout, _ref(run), "scan", business, payload=["f", 1])
    assert (first.replayed, first.value) == (False, "m1") and _written(w, "m1") == 1
    again = run_job_activity(checkout, _ref(run), "scan", business, payload=["f", 1])
    assert (
        again.replayed is True and again.value is None and len(ran) == 1 and _written(w, "m1") == 1
    )
    with w.root() as c:
        assert c.execute(
            "SELECT count(*) FROM sbam.job_operations WHERE activity_id='scan'"
        ).fetchone() == (1,)
        assert c.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action='JOB_ACTIVITY_COMMITTED' AND entity_id=%s",
            (run,),
        ).fetchone() == (1,)


def test_jc02_the_same_activity_with_another_payload_is_a_conflict_and_changes_nothing(
    rig: Any,
) -> None:
    w, checkout, project = rig
    run = "run-" + uuid.uuid4().hex[:10]
    _grant(w, project, run)
    run_job_activity(checkout, _ref(run), "scan", _write("c1"), payload=["a"])
    with pytest.raises(JobRefusedError):
        run_job_activity(checkout, _ref(run), "scan", _write("c2"), payload=["b"])
    assert _written(w, "c2") == 0


def test_jc03_a_revoked_or_unknown_run_is_refused_before_any_business(rig: Any) -> None:
    w, checkout, project = rig
    run = "run-" + uuid.uuid4().hex[:10]
    _grant(w, project, run)
    with w.as_("a_cmd", autocommit=True) as c:
        assert c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')", (project, WF, run)
        ).fetchone() == (1,)
    ran: list[int] = []
    for ref in (_ref(run), _ref("never-granted")):
        with pytest.raises(JobRefusedError):
            run_job_activity(checkout, ref, "scan", lambda s: ran.append(1), payload=[])
    assert ran == []
    with w.root() as c:
        assert c.execute("SELECT count(*) FROM sbam.job_operations").fetchone() == (0,)


def test_jc04_a_suspended_tenant_or_archived_project_refuses_the_run(rig: Any) -> None:
    w, checkout, project = rig
    run = "run-" + uuid.uuid4().hex[:10]
    _grant(w, project, run)
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (project,))
    with pytest.raises(JobRefusedError):
        run_job_activity(checkout, _ref(run), "scan", _write("p1"), payload=[])
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ACTIVE' WHERE id=%s", (project,))
        c.execute("UPDATE sbam.tenants SET status='SUSPENDED' WHERE id=%s", (A,))
    with pytest.raises(JobRefusedError):
        run_job_activity(checkout, _ref(run), "scan", _write("p2"), payload=[])
    assert _written(w, "p1") == _written(w, "p2") == 0


def test_jc05_a_failing_business_step_rolls_everything_back_and_a_retry_runs_it(rig: Any) -> None:
    w, checkout, project = rig
    run = "run-" + uuid.uuid4().hex[:10]
    _grant(w, project, run)

    def boom(session: Session) -> None:
        _write("b1")(session)
        raise RuntimeError("business failure")

    with pytest.raises(RuntimeError):
        run_job_activity(checkout, _ref(run), "scan", boom, payload=[])
    with w.root() as c:
        assert c.execute("SELECT count(*) FROM sbam.job_operations").fetchone() == (
            0,
        )  # the slot went with it
    assert _written(w, "b1") == 0
    ok = run_job_activity(checkout, _ref(run), "scan", _write("b2"), payload=[])
    assert ok.replayed is False and _written(w, "b2") == 1


def test_jc06_a_revocation_waits_for_the_in_flight_activity_which_then_finishes_atomically(
    rig: Any,
) -> None:
    w, checkout, project = rig
    run = "run-" + uuid.uuid4().hex[:10]
    _grant(w, project, run)
    inside, release = threading.Event(), threading.Event()
    result: dict[str, Any] = {}

    def slow(session: Session) -> str:
        inside.set()
        release.wait(timeout=20)
        return _write("w1")(session)

    def activity() -> None:
        try:
            result["activity"] = run_job_activity(checkout, _ref(run), "scan", slow, payload=[])
        except BaseException as exc:
            result["activity"] = exc

    def revoke() -> None:
        with w.as_("a_cmd", autocommit=True) as c:
            started = time.monotonic()
            result["revoked"] = c.execute(
                "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')", (project, WF, run)
            ).fetchone()[0]
            result["waited"] = time.monotonic() - started

    t1 = threading.Thread(target=activity)
    t1.start()
    assert inside.wait(timeout=20)
    t2 = threading.Thread(target=revoke)
    t2.start()
    time.sleep(1.0)  # the revocation is blocked on the activity's held SHARE locks
    assert "revoked" not in result
    release.set()
    t1.join(timeout=30)
    t2.join(timeout=30)
    assert (
        getattr(result["activity"], "replayed", None) is False and _written(w, "w1") == 1
    )  # finish-then-refuse
    assert result["revoked"] == 1 and result["waited"] >= 0.9
    with pytest.raises(JobRefusedError):  # and the next activity of that run is refused
        run_job_activity(checkout, _ref(run), "next", _write("w2"), payload=[])


def _counts(w: World) -> tuple[int, int]:
    """(journal slots, committed-activity audit rows): what `run_job_activity` writes and a check must not."""
    with w.root() as c:
        slots = c.execute("SELECT count(*) FROM sbam.job_operations").fetchone()[0]
        audit = c.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action='JOB_ACTIVITY_COMMITTED'"
        ).fetchone()[0]
    return int(slots), int(audit)


def test_jc07_assert_live_passes_for_a_live_run_and_writes_nothing(rig: Any) -> None:
    """The pre-external-call check: same routine as the commit path, but no journal slot and no audit row,
    and it can be repeated (a journal slot would make the second call a replay/conflict)."""
    w, checkout, project = rig
    run = "run-" + uuid.uuid4().hex[:10]
    _grant(w, project, run)
    before = _counts(w)
    assert_job_run_live(checkout, _ref(run))
    assert_job_run_live(checkout, _ref(run))
    assert _counts(w) == before


def test_jc08_assert_live_refuses_a_revoked_or_unknown_run(rig: Any) -> None:
    w, checkout, project = rig
    run = "run-" + uuid.uuid4().hex[:10]
    _grant(w, project, run)
    assert_job_run_live(checkout, _ref(run))  # live first
    with w.as_("a_cmd", autocommit=True) as c:
        assert c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')", (project, WF, run)
        ).fetchone() == (1,)
    for ref in (_ref(run), _ref("never-granted")):
        with pytest.raises(JobRefusedError):
            assert_job_run_live(checkout, ref)


def test_jc09_assert_live_refuses_an_archived_project_or_a_suspended_tenant(rig: Any) -> None:
    w, checkout, project = rig
    run = "run-" + uuid.uuid4().hex[:10]
    _grant(w, project, run)
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (project,))
    with pytest.raises(JobRefusedError):
        assert_job_run_live(checkout, _ref(run))
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ACTIVE' WHERE id=%s", (project,))
        c.execute("UPDATE sbam.tenants SET status='SUSPENDED' WHERE id=%s", (A,))
    with pytest.raises(JobRefusedError):
        assert_job_run_live(checkout, _ref(run))


def test_jc10_assert_live_refuses_without_a_fixed_principal_binding(rig: Any) -> None:
    """Fail closed: a session without the tenant's JOB binding is never an authority."""
    w, checkout, project = rig
    run = "run-" + uuid.uuid4().hex[:10]
    _grant(w, project, run)
    original: Callable[[uuid.UUID, PrincipalPurpose], Session] = checkout.for_tenant

    def unbound(tenant: uuid.UUID, purpose: PrincipalPurpose) -> Session:
        session = original(tenant, purpose)
        session.info.pop("fixed_principal_binding")
        return session

    checkout.for_tenant = unbound
    with pytest.raises(JobRefusedError):
        assert_job_run_live(checkout, _ref(run))
