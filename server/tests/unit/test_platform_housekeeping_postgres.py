# ruff: noqa: S106, E501
"""Audit R19 / ADR 0048 on real PostgreSQL through the restricted platform-job LOGIN: invitation
expiry and outbox hard deletion (delivered > 30 d, terminal failure > 90 d, never held/pending/
sending/retrying), count-only audit evidence, bounds, and no table access for the login."""

import uuid
from typing import Any

import psycopg
import pytest
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.provisioning import install_barriers, install_platform_interface
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import DSN, migrate

pytest_plugins = ("test_project_tenant_root_postgres",)
T1, T2 = uuid.uuid4(), uuid.uuid4()
JOB, WS = "bam_pj_hk", "bam_ws_hk"
NOW = "2026-12-08T12:00:00+00"


def _tenant(conn: Any, tid: uuid.UUID, name: str) -> None:
    conn.execute(
        "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES(%s,%s,'ACTIVE',1)", (tid, name)
    )


def _mail(conn: Any, tid: uuid.UUID, state: str, days_old: int, hold: bool = False) -> uuid.UUID:
    mid = uuid.uuid4()
    conn.execute(
        "INSERT INTO sbam.email_outbox(id,tenant_id,kind,to_email,subject,template,state,"
        "idempotency_key,attempt_count,sent_at,legal_hold,row_version,created_at,updated_at) "
        "VALUES(%s,%s,'INVITATION','jane.doe@acme.example','Hello','invitation',%s,%s,0,"
        "CASE WHEN %s='SENT' THEN %s::timestamptz - make_interval(days=>%s) END,%s,1,"
        "%s::timestamptz - make_interval(days=>%s),%s::timestamptz - make_interval(days=>%s))",
        (mid, tid, state, f"k-{mid}", state, NOW, days_old, hold, NOW, days_old, NOW, days_old),
    )
    return mid


def _invitation(
    conn: Any, tid: uuid.UUID, expires_days_from_now: int, state: str = "PENDING"
) -> uuid.UUID:
    iid = uuid.uuid4()
    conn.execute(
        "INSERT INTO sbam.invitations(id,tenant_id,email,roles,membership,state,token_hash,expires_at,"
        "last_sent_at,resend_count,row_version) VALUES(%s,%s,%s,ARRAY['sbam-fde'],false,%s,%s,"
        "%s::timestamptz + make_interval(days=>%s),%s::timestamptz,0,1)",
        (iid, tid, f"{iid}@acme.example", state, f"h{iid}", NOW, expires_days_from_now, NOW),
    )
    return iid


def _as(root_db: str, login: str, password: str) -> Any:
    base: dict[str, Any] = dict(psycopg.conninfo.conninfo_to_dict(root_db))
    base.update(user=login, password=password)
    return psycopg.connect(autocommit=True, **base)


@pytest.fixture
def platform(root_db: str):  # type: ignore[no-untyped-def]
    assert DSN is not None
    migrate(root_db, "upgrade", "head")
    with psycopg.connect(DSN, autocommit=True) as root:
        for role in ("bam_guard_owner", "bam_platform_owner", JOB, WS):
            assert not root.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone()
        root.execute("CREATE ROLE bam_guard_owner NOLOGIN NOSUPERUSER NOBYPASSRLS")
    engine = create_engine(
        root_db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    try:
        with engine.begin() as conn:
            install_registry(conn)
            install_barriers(conn)
            install_platform_interface(
                conn, job_login=JOB, password="j", workspace_login=WS, workspace_password="w"
            )
        yield root_db
    finally:
        engine.dispose()
        with psycopg.connect(root_db, autocommit=True) as conn:
            for role in ("bam_guard_owner", "bam_platform_owner", JOB, WS):
                conn.execute(f"DROP OWNED BY {role} CASCADE")
        with psycopg.connect(DSN, autocommit=True) as root:
            for role in ("bam_guard_owner", "bam_platform_owner", JOB, WS):
                root.execute(f"DROP ROLE IF EXISTS {role}")


def test_hk_pg01_outbox_retention_deletes_exactly_the_eligible_rows(platform: str) -> None:
    with psycopg.connect(platform, autocommit=True) as conn:
        _tenant(conn, T1, "A")
        _tenant(conn, T2, "B")
        gone = {
            _mail(conn, T1, "SENT", 31),
            _mail(conn, T1, "SENT", 400),
            _mail(conn, T2, "DEAD", 91),
        }
        kept = {
            _mail(conn, T1, "SENT", 29),  # delivered, still inside 30 days
            _mail(conn, T1, "DEAD", 89),  # failed, still inside 90 days
            _mail(conn, T1, "DEAD", 60),
            _mail(conn, T2, "SENT", 31, hold=True),  # held: never, whatever its age
            _mail(conn, T2, "DEAD", 500, hold=True),
            _mail(conn, T1, "PENDING", 400),  # still to be sent
            _mail(conn, T1, "SENDING", 400),  # claimed by a dispatcher
            _mail(conn, T2, "FAILED", 400),  # retrying
        }
    with _as(platform, JOB, "j") as job:
        rows = job.execute(
            "SELECT * FROM bam_platform.purge_email_outbox_v1(%s::timestamptz,30,90,5000)", (NOW,)
        ).fetchall()
        assert sorted((r[1], r[2]) for r in rows) == [("DEAD", 1), ("SENT", 2)]
    with psycopg.connect(platform, autocommit=True) as conn:
        left = {r[0] for r in conn.execute("SELECT id FROM sbam.email_outbox")}
        assert left == kept and not (left & gone)
        audits = conn.execute(
            "SELECT tenant_id, after FROM sbam.audit_log WHERE action='EMAIL_OUTBOX_PURGED' ORDER BY (after->>'state')"
        ).fetchall()
        assert {(a[0], a[1]["state"], a[1]["purged"]) for a in audits} == {
            (T2, "DEAD", 1),
            (T1, "SENT", 2),
        }
        evidence = str(audits)
        assert "jane.doe" not in evidence and "acme.example" not in evidence  # counts only, no PII
    with _as(platform, JOB, "j") as job:  # a second pass finds nothing more
        assert job.execute(
            "SELECT count(*) FROM bam_platform.purge_email_outbox_v1(%s::timestamptz,30,90,5000)",
            (NOW,),
        ).fetchone() == (0,)


def test_hk_pg02_retention_is_configurable_and_the_parameters_are_bounded(platform: str) -> None:
    with psycopg.connect(platform, autocommit=True) as conn:
        _tenant(conn, T1, "A")
        _mail(conn, T1, "SENT", 10)
        _mail(conn, T1, "DEAD", 10)
    with _as(platform, JOB, "j") as job:
        rows = job.execute(
            "SELECT * FROM bam_platform.purge_email_outbox_v1(%s::timestamptz,7,7,5000)", (NOW,)
        ).fetchall()
        assert sum(r[2] for r in rows) == 2  # 7-day windows: both are old enough
        for bad in ((0, 90, 10), (30, 0, 10), (30, 90, 0), (30, 90, 5001), (-1, 90, 10)):
            with pytest.raises(psycopg.errors.InvalidParameterValue):
                job.execute(
                    "SELECT * FROM bam_platform.purge_email_outbox_v1(%s::timestamptz,%s,%s,%s)",
                    (NOW, *bad),
                )
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            job.execute("SELECT * FROM bam_platform.purge_email_outbox_v1(NULL,30,90,10)")


def test_hk_pg03_a_batch_limit_is_honoured_and_the_client_loops(platform: str) -> None:
    with psycopg.connect(platform, autocommit=True) as conn:
        _tenant(conn, T1, "A")
        for _ in range(7):
            _mail(conn, T1, "SENT", 60)
    with _as(platform, JOB, "j") as job:
        first = job.execute(
            "SELECT * FROM bam_platform.purge_email_outbox_v1(%s::timestamptz,30,90,3)", (NOW,)
        ).fetchall()
        assert sum(r[2] for r in first) == 3  # one bounded batch
    with psycopg.connect(platform, autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM sbam.email_outbox").fetchone() == (4,)


def test_hk_pg04_invitations_expire_with_a_tenant_audit_row_each(platform: str) -> None:
    with psycopg.connect(platform, autocommit=True) as conn:
        _tenant(conn, T1, "A")
        _tenant(conn, T2, "B")
        late = [_invitation(conn, T1, -2), _invitation(conn, T2, -1)]
        live = _invitation(conn, T1, 5)
        done = _invitation(conn, T1, -9, state="ACCEPTED")  # not pending: never touched
    with _as(platform, JOB, "j") as job:
        assert job.execute(
            "SELECT bam_platform.expire_invitations_v1(%s::timestamptz,100)", (NOW,)
        ).fetchone() == (2,)
        assert job.execute(
            "SELECT bam_platform.expire_invitations_v1(%s::timestamptz,100)", (NOW,)
        ).fetchone() == (0,)
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            job.execute("SELECT bam_platform.expire_invitations_v1(%s::timestamptz,0)", (NOW,))
    with psycopg.connect(platform, autocommit=True) as conn:
        states: dict[Any, Any] = dict(
            conn.execute("SELECT id,state FROM sbam.invitations").fetchall()
        )
        assert [states[i] for i in late] == ["EXPIRED", "EXPIRED"]
        assert states[live] == "PENDING" and states[done] == "ACCEPTED"
        n = conn.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action='INVITATION_EXPIRED'"
        ).fetchone()
        assert n == (2,)


def test_hk_pg05_the_login_has_no_table_access_and_only_the_reviewed_routines(
    platform: str,
) -> None:
    with _as(platform, JOB, "j") as job:
        for sql in (
            "SELECT * FROM sbam.email_outbox",
            "DELETE FROM sbam.email_outbox",
            "UPDATE sbam.invitations SET state='EXPIRED'",
            "SELECT * FROM sbam.invitations",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                job.execute(sql)
    with _as(platform, WS, "w") as ws:  # the workspace login may run neither housekeeping routine
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            ws.execute(
                "SELECT * FROM bam_platform.purge_email_outbox_v1(%s::timestamptz,30,90,10)", (NOW,)
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            ws.execute("SELECT bam_platform.expire_invitations_v1(%s::timestamptz,10)", (NOW,))
    with psycopg.connect(platform, autocommit=True) as conn:
        public = conn.execute(
            "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
            "WHERE n.nspname='bam_platform' AND p.proname IN ('purge_email_outbox_v1','expire_invitations_v1') "
            "AND has_function_privilege('public', p.oid, 'EXECUTE')"
        ).fetchone()
        assert public == (0,)
