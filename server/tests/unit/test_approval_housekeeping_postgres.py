# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""`bam_platform.purge_account_approvals_v1` on real PostgreSQL: only unconsumed intents past retention are removed,
a CONSUMED approval never, one count-only audit row per tenant, bounded, callable by the platform-job LOGIN only.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import psycopg
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_account_authority_postgres import OP, OPS, PJ, WS, acct
from test_central_authority_postgres import UA, UB, A, B, World, as_login, w

pytest_plugins = ("test_project_tenant_root_postgres",)
PURGE = "SELECT * FROM bam_platform.purge_account_approvals_v1(%s,%s,%s)"
NOW = datetime.now(UTC)


@pytest.fixture
def hk(acct: World):  # type: ignore[no-untyped-def]
    from sbam_api.tenancy.provisioning import install_approval_housekeeping

    engine = create_engine(
        acct.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    try:
        with engine.begin() as conn:
            install_approval_housekeeping(conn, login=PJ)
        yield acct
    finally:
        engine.dispose()


def _approval(
    w: World, tenant: uuid.UUID, actor: uuid.UUID, state: str, age_days: int
) -> uuid.UUID:
    aid = uuid.uuid4()
    attempts = 3 if state == "LOCKED" else 0
    with w.root() as c:
        c.execute(
            "INSERT INTO sbam.account_approvals(id,tenant_id,actor_id,actor_sub,session_id,approval_email,request_snapshot,code_digest,key_version,expires_at,state,attempts,idempotency_key,request_fingerprint,row_version) "
            "VALUES(%s,%s,%s,'sub','sid','a@example.test',%s::json,%s,1,%s,%s,%s,%s,%s,1)",
            (
                aid,
                tenant,
                actor,
                f'{{"purpose":"CREATE","target_email":"t@example.test","target_role":"sbam-admin","tenant_id":"{tenant}"}}',
                "a" * 64,
                NOW - timedelta(days=age_days),
                state,
                attempts,
                "idem-" + aid.hex[:12],
                "b" * 64,
            ),
        )
    return aid


def _count(w: World, *ids: uuid.UUID) -> int:
    with w.root() as c:
        return int(
            c.execute(
                "SELECT count(*) FROM sbam.account_approvals WHERE id = ANY(%s)", (list(ids),)
            ).fetchone()[0]
        )


def _purge(w: World, days: int = 30, limit: int = 100, who: str = PJ) -> list[tuple[Any, ...]]:
    with as_login(w, who) as c:
        return cast(list[tuple[Any, ...]], c.execute(PURGE, (NOW, days, limit)).fetchall())


def test_hk01_only_unconsumed_intents_past_retention_are_removed_per_tenant_with_count_only_audit(
    hk: World,
) -> None:
    old = [_approval(hk, A, UA, s, 40) for s in ("PENDING", "EXPIRED", "LOCKED")]
    recent = _approval(hk, A, UA, "EXPIRED", 10)
    consumed = _approval(hk, A, UA, "CONSUMED", 400)
    other = _approval(hk, B, UB, "LOCKED", 90)
    rows = _purge(hk)
    assert sorted((str(t), n) for t, n in rows) == sorted([(str(A), 3), (str(B), 1)])
    assert _count(hk, *old, other) == 0 and _count(hk, recent, consumed) == 2
    with hk.root() as c:
        audits = c.execute(
            "SELECT tenant_id, after::text FROM sbam.audit_log WHERE action='ACCOUNT_APPROVAL_PURGED'"
        ).fetchall()
    assert len(audits) == 2 and all(
        '"purged"' in a and "digest" not in a and "@" not in a for _, a in audits
    )
    assert _purge(hk) == []  # idempotent


def test_hk02_the_batch_is_bounded_and_the_retention_floor_is_enforced(hk: World) -> None:
    ids = [_approval(hk, A, UA, "EXPIRED", 40) for _ in range(5)]
    assert sum(n for _, n in _purge(hk, limit=2)) == 2 and _count(hk, *ids) == 3
    for bad in ((6, 10), (30, 0), (30, 5001)):
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            _purge(hk, days=bad[0], limit=bad[1])
    assert _count(hk, *ids) == 3


def test_hk03_only_the_platform_job_login_can_run_it(hk: World) -> None:
    _approval(hk, A, UA, "EXPIRED", 40)
    for who in (WS, OPS, OP):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _purge(hk, who=who)
    with hk.as_("a_cmd") as t, pytest.raises(psycopg.errors.InsufficientPrivilege):
        t.execute(PURGE, (NOW, 30, 10))


def test_hk04_the_routine_is_in_the_drift_registry_and_the_activation_gate(hk: World) -> None:
    from sbam_api.db.routine_registry import routine_drift
    from sbam_api.tenancy.activate_routing import approval_housekeeping_problems

    engine = create_engine(
        hk.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    try:
        with engine.begin() as conn:
            assert approval_housekeeping_problems(conn) == []
            drift = routine_drift(conn)
            assert "purge_account_approvals_v1" not in " ".join(
                drift.missing + drift.changed + drift.unexpected
            )
            conn.exec_driver_sql(
                "GRANT EXECUTE ON FUNCTION bam_platform.purge_account_approvals_v1(timestamptz,integer,integer) TO PUBLIC"
            )
            assert any("PUBLIC" in p for p in approval_housekeeping_problems(conn))
    finally:
        engine.dispose()
