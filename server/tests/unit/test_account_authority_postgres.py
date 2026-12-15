# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""ACCOUNT session authority (migration 0107): a verified account that has NOT selected a workspace is admitted,
revoked and logged-out-everywhere through `bam_platform.account_*` on the workspace LOGIN, fail-closed, on real
PostgreSQL. Before this a no-tenant `/me` or `/workspaces` was never admitted, so a revoked cookie kept answering.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_central_authority_postgres import (
    DSN,
    ISSUER,
    SUB_A,
    SUB_B,
    UA,
    UB,
    World,
    as_login,
    w,
)

pytest_plugins = ("test_project_tenant_root_postgres",)
WS, OPS, OP, PJ = "bam_ws_acc", "bam_ops_acc", "bam_op_acc", "bam_pj_acc"
AADMIT = "SELECT * FROM bam_platform.account_admit_v1(%s,%s,%s,%s::timestamptz,%s,%s,%s)"
ROLES = ("bam_platform_owner", WS, OPS, OP, PJ)


@pytest.fixture
def acct(w: World):  # type: ignore[no-untyped-def]
    from sbam_api.tenancy.provisioning import (
        install_account_authority,
        install_operator_authority,
        install_platform_interface,
    )

    engine = create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    for role in ROLES:
        with psycopg.connect(DSN or "", autocommit=True) as root:
            assert not root.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone()
    try:
        with engine.begin() as conn:
            install_platform_interface(
                conn, job_login=PJ, password="j", workspace_login=WS, workspace_password="w"
            )
            install_operator_authority(
                conn, operator_login=OP, password="o", session_login=OPS, session_password="s"
            )
            install_account_authority(conn, login=WS)
        yield w
    finally:
        engine.dispose()
        with psycopg.connect(w.db, autocommit=True) as c:
            for role in ROLES:
                c.execute(f'DROP OWNED BY "{role}" CASCADE')
        with psycopg.connect(DSN or "", autocommit=True) as root:
            for role in ROLES:
                root.execute(f'DROP ROLE IF EXISTS "{role}"')


def _admit(
    c: Any, sid: str, *, sub: str = SUB_A, age: int = 5, human: bool = True
) -> tuple[str, str | None]:
    when = datetime.now(UTC) - timedelta(seconds=age)
    row = c.execute(AADMIT, (ISSUER, sub, sid, when, 300, 14400, human)).fetchone()
    return row[0], row[1]


def test_acc01_an_account_without_a_workspace_is_admitted_then_revoked(acct: World) -> None:
    assert (
        acct.admit("a_cmd", SUB_A, UA, "tenant-sid")[0] == "ALLOW"
    )  # the principal exists (it signed in somewhere)
    with as_login(acct, WS) as c:
        assert _admit(c, "acct-1") == ("ALLOW", None)
        assert _admit(c, "acct-1", human=False) == ("ALLOW", None)
        assert c.execute(
            "SELECT bam_platform.account_revoke_session_v1(%s,%s)", (ISSUER, "acct-1")
        ).fetchone() == (True,)
        assert _admit(c, "acct-1") == (
            "DENY",
            "admission_revoked",
        )  # the revoked cookie is a 401 now


def test_acc02a_a_provisioned_account_that_never_selected_a_workspace_is_registered_and_admitted(
    acct: World,
) -> None:
    """First sign-in / zero workspaces: a BAM user row exists but no principal yet. Admitted (registered on first
    sight, like the tenant admission); a user row that is not ACTIVE/INVITED, or no row at all, is an orphan: DENY.
    """
    with as_login(acct, WS) as c:
        assert _admit(c, "first-1", sub=SUB_B) == (
            "ALLOW",
            None,
        )  # provisioned in tenant B, never signed in
    with acct.root() as r:
        assert r.execute(
            "SELECT count(*) FROM sbam.principal_identities WHERE subject=%s AND binding_state='ACTIVE'",
            (SUB_B,),
        ).fetchone() == (1,)
        r.execute("UPDATE sbam.users SET status='DEACTIVATED' WHERE keycloak_sub=%s", (SUB_A,))
    with as_login(acct, WS) as c:
        assert _admit(c, "first-2", sub=SUB_A) == (
            "DENY",
            "no_current_grant",
        )  # a deactivated, never-registered account
        assert _admit(c, "first-3", sub="orphan-kc-user") == (
            "DENY",
            "no_current_grant",
        )  # no BAM row at all
    assert (
        acct.admit("b_cmd", SUB_B, UB, "tenant-b-sid")[0] == "ALLOW"
    )  # and the tenant admission still finds the principal


def test_acc02_unknown_subjects_and_issuers_are_denied_closed(acct: World) -> None:
    with as_login(acct, WS) as c:
        assert _admit(c, "x-1", sub="stranger") == ("DENY", "no_current_grant")
        when = datetime.now(UTC)
        assert c.execute(
            AADMIT, ("https://other/realms/x", SUB_A, "x-2", when, 300, 14400, True)
        ).fetchone()[:2] == (
            "DENY",
            "no_current_grant",
        )


def test_acc03_a_tenant_logout_everywhere_kills_the_account_session_and_a_new_sid_with_an_old_auth_time(
    acct: World,
) -> None:
    assert acct.admit("a_cmd", SUB_A, UA, "tenant-sid")[0] == "ALLOW"
    with as_login(acct, WS) as c:
        assert _admit(c, "acct-2") == ("ALLOW", None)
    with acct.as_(
        "a_cmd"
    ) as t:  # logout everywhere through a tenant session bumps the principal epoch + horizon
        t.execute("SELECT bam_auth.revoke_all_v1(%s,%s,%s)", (ISSUER, SUB_A, "tenant-sid"))
        t.commit()
    with as_login(acct, WS) as c:
        assert _admit(c, "acct-2") == ("DENY", "admission_revoked")
        assert _admit(c, "acct-new", age=3600) == (
            "DENY",
            "stale_authentication",
        )  # pre-logout auth_time
        assert _admit(c, "acct-fresh", age=0) == ("ALLOW", None)  # a genuinely new sign-in is fine


def test_acc04_logout_everywhere_with_no_workspace_bumps_the_account_epoch(acct: World) -> None:
    assert acct.admit("a_cmd", SUB_A, UA, "tenant-sid")[0] == "ALLOW"
    with as_login(acct, WS) as c:
        assert _admit(c, "acct-3") == ("ALLOW", None)
        epoch = c.execute(
            "SELECT bam_platform.account_revoke_all_v1(%s,%s,%s)", (ISSUER, SUB_A, "acct-3")
        ).fetchone()[0]
        assert epoch >= 1
        assert _admit(c, "acct-3") == ("DENY", "admission_revoked")
        with pytest.raises(
            psycopg.errors.InvalidParameterValue
        ):  # not the caller's own admitted session
            c.execute(
                "SELECT bam_platform.account_revoke_all_v1(%s,%s,%s)",
                (ISSUER, SUB_A, "someone-elses"),
            )
    assert (
        acct.admit("a_cmd", SUB_A, UA, "tenant-sid")[0] == "DENY"
    )  # every tenant session of the account died too


def test_acc05_only_the_workspace_login_can_call_the_account_routines(acct: World) -> None:
    sig = "SELECT * FROM bam_platform.account_admit_v1(%s,%s,%s,now(),300,14400,true)"
    with acct.as_("a_cmd") as t:  # a tenant principal
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            t.execute(sig, (ISSUER, SUB_A, "s"))
    with as_login(acct, OPS) as o:  # the operator session login
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            o.execute(sig, (ISSUER, SUB_A, "s"))
    with as_login(acct, WS) as c:  # and the account login cannot reach the operator authority
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT bam_platform.operator_grant_v1(%s,'x','y')", (ISSUER,))


def test_acc06_the_activation_gate_checks_the_grants_and_the_reviewed_bodies(acct: World) -> None:
    from sbam_api.tenancy.activate_routing import account_authority_problems

    engine = create_engine(
        acct.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    try:
        with engine.connect() as conn:
            assert account_authority_problems(conn) == []
        with psycopg.connect(acct.db, autocommit=True) as root:
            root.execute(
                "GRANT EXECUTE ON FUNCTION bam_platform.account_admit_v1(text,text,text,timestamptz,integer,integer,boolean) TO PUBLIC"
            )
        with engine.connect() as conn:
            assert any("granted to PUBLIC" in p for p in account_authority_problems(conn))
    finally:
        engine.dispose()
