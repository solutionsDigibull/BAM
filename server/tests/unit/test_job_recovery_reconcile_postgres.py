# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""Recovery-grant reconciler (RED-approved, migration 0117), real PostgreSQL, real JOB / COMMAND logins.
Covers: a current-stamp grant survives, a stale generation / mismatched deployment / legacy NULL stamp is
revoked with `revoke_reason='recovery_fenced'`, an already-revoked grant is left alone, cross-tenant
isolation, bounded negatives, EXECUTE is JOB-only, and the worker-level reconcile function's one-audit-row
idempotency and its no-op without a tenant (legacy, unrouted)."""

import uuid
from dataclasses import dataclass
from typing import Any

import psycopg
import pytest
from job_permit import DEPLOYMENT, GENERATION, permit
from sbam_api.identity.recovery_reconcile import ReconcileResult, reconcile_recovery_grants
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_central_authority_postgres import A, B, World, w
from test_job_command_postgres import rig  # noqa: F401
from test_job_recovery_system_postgres import _count

pytest_plugins = ("test_project_tenant_root_postgres",)

_INSERT_GRANT = (
    "INSERT INTO sbam.job_run_grants(id,tenant_id,project_id,temporal_workflow_id,temporal_run_id,"
    "authority_class,origin_user_id,started_at,lease_until,max_until,revision,recovery_generation,"
    "deployment_id,revoked_at,revoke_reason,row_version) "
    "VALUES(%s,%s,%s,%s,%s,'TENANT_DURABLE',NULL,now(),now()+interval '1 hour',now()+interval '2 hours',"
    "1,%s,%s,%s,%s,1)"
)


_UNSET: Any = object()  # distinguishes "use the current permit" from an explicit None under test


def _grant(
    w: World,
    tenant: uuid.UUID,
    project: uuid.UUID,
    run: str,
    *,
    g: int | None,
    d: str | None,
    revoked: bool = False,
    reason: str | None = None,
) -> uuid.UUID:
    gid = uuid.uuid4()
    with w.root() as c:
        c.execute(
            _INSERT_GRANT,
            (gid, tenant, project, f"wf-{run}", run, g, d, None, None),
        )
        if revoked:  # revoked_at and revoke_reason are a pair (ck_job_run_grants_revocation_pair)
            c.execute(
                "UPDATE sbam.job_run_grants SET revoked_at=now(), revoke_reason=%s WHERE id=%s",
                (reason, gid),
            )
    return gid


@dataclass(frozen=True)
class _Grant:
    revoked_at: Any
    revoke_reason: str | None
    revision: int
    row_version: int


def _row(w: World, gid: uuid.UUID) -> _Grant:
    with w.root() as c:
        row = c.execute(
            "SELECT revoked_at, revoke_reason, revision, row_version FROM sbam.job_run_grants WHERE id=%s",
            (gid,),
        ).fetchone()
        return _Grant(*row)


def _revoke(checkout: Any, *, g: int | None = _UNSET, d: str | None = _UNSET) -> Any:
    gen, dep, _until = permit()
    session = checkout.for_tenant(A, PrincipalPurpose.JOB)
    try:
        value = session.execute(
            text("SELECT bam_auth.revoke_stale_recovery_grants_v1(:g, :d)"),
            {"g": gen if g is _UNSET else g, "d": dep if d is _UNSET else d},
        ).scalar()
        session.commit()
        return value
    except DBAPIError as exc:
        session.rollback()
        assert "authority refused" in str(exc.orig), exc
        return "REFUSED"
    finally:
        session.close()


def test_rr01_a_current_stamp_survives_and_a_stale_generation_is_revoked(rig: Any) -> None:
    w, checkout, project = rig
    live = _grant(w, A, project, "rr01-live", g=GENERATION, d=DEPLOYMENT)
    stale = _grant(w, A, project, "rr01-stale", g=GENERATION + 1, d=DEPLOYMENT)
    assert _revoke(checkout) == 1
    assert _row(w, live).revoked_at is None
    row = _row(w, stale)
    assert row.revoked_at is not None and row.revoke_reason == "recovery_fenced"
    assert row.revision == 2 and row.row_version == 2


def test_rr02_a_mismatched_deployment_id_with_the_same_generation_is_also_revoked(rig: Any) -> None:
    w, checkout, project = rig
    gid = _grant(w, A, project, "rr02", g=GENERATION, d="other-deployment")
    assert _revoke(checkout) == 1
    assert _row(w, gid).revoke_reason == "recovery_fenced"


def test_rr03_a_legacy_null_stamped_grant_minted_before_the_fence_existed_is_revoked(
    rig: Any,
) -> None:
    w, checkout, project = rig
    gid = _grant(w, A, project, "rr03", g=None, d=None)
    assert _revoke(checkout) == 1
    assert _row(w, gid).revoke_reason == "recovery_fenced"


def test_rr04_an_already_revoked_grant_is_left_alone_and_not_double_counted(rig: Any) -> None:
    w, checkout, project = rig
    gid = _grant(
        w, A, project, "rr04", g=GENERATION + 1, d=DEPLOYMENT, revoked=True, reason="cancelled"
    )
    assert _revoke(checkout) == 0
    row = _row(w, gid)
    assert row.revoke_reason == "cancelled" and row.revision == 1  # untouched


def test_rr05_cross_tenant_a_stale_grant_of_tenant_b_is_never_touched_by_as_login(rig: Any) -> None:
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
    b_stale = _grant(w, B, other_project, "rr05-b", g=GENERATION + 1, d=DEPLOYMENT)
    a_stale = _grant(w, A, project, "rr05-a", g=GENERATION + 1, d=DEPLOYMENT)
    assert _revoke(checkout) == 1  # only tenant A's own stale grant
    assert _row(w, b_stale).revoked_at is None
    assert _row(w, a_stale).revoked_at is not None


def test_rr06_bounded_negatives_refuse_and_revoke_nothing(rig: Any) -> None:
    w, checkout, project = rig
    stale = _grant(w, A, project, "rr06", g=GENERATION + 1, d=DEPLOYMENT)
    for kwargs in (
        {"g": None},
        {"g": -1},
        {"d": None},
        {"d": ""},
        {"d": "x" * 101},
    ):
        assert _revoke(checkout, **kwargs) == "REFUSED"
    assert _row(w, stale).revoked_at is None  # nothing was revoked by any refused call


def test_rr07_execute_is_job_only_the_command_group_cannot_call_it(rig: Any) -> None:
    w, _checkout, _project = rig
    gen, dep, _until = permit()
    with (
        w.as_("a_cmd") as c,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        c.execute("SELECT bam_auth.revoke_stale_recovery_grants_v1(%s,%s)", (gen, dep))


def test_rr08_the_reconciler_revokes_through_run_per_tenant_and_writes_one_evidence_row(
    rig: Any,
) -> None:
    w, checkout, project = rig
    stale = _grant(w, A, project, "rr08", g=GENERATION + 1, d=DEPLOYMENT)
    session = checkout.for_tenant(A, PrincipalPurpose.JOB)
    try:
        result = reconcile_recovery_grants(session, "rr08-corr", A)
        assert result == ReconcileResult(revoked=1)
    finally:
        session.close()
    assert _row(w, stale).revoke_reason == "recovery_fenced"
    assert (
        _count(
            w,
            "SELECT count(*) FROM sbam.audit_log WHERE action='RECOVERY_GRANTS_RECONCILED' AND tenant_id=%s",
            A,
        )
        == 1
    )
    # a replay of the same correlation id finds nothing left to revoke and writes no second row
    session = checkout.for_tenant(A, PrincipalPurpose.JOB)
    try:
        assert reconcile_recovery_grants(session, "rr08-corr", A) == ReconcileResult(revoked=0)
    finally:
        session.close()
    assert (
        _count(
            w,
            "SELECT count(*) FROM sbam.audit_log WHERE action='RECOVERY_GRANTS_RECONCILED' AND tenant_id=%s",
            A,
        )
        == 1
    )


def test_rr09_without_a_tenant_the_legacy_single_pass_is_a_clean_no_op(rig: Any) -> None:
    w, checkout, _project = rig
    session = checkout.for_tenant(A, PrincipalPurpose.JOB)
    try:
        assert reconcile_recovery_grants(session, "rr09-corr", None) == ReconcileResult(revoked=0)
    finally:
        session.close()
    assert (
        _count(w, "SELECT count(*) FROM sbam.audit_log WHERE action='RECOVERY_GRANTS_RECONCILED'")
        == 0
    )
