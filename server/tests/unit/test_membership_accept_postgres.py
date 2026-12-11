# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""`bam_platform.accept_membership_v1` (candidate, NOT wired): an existing verified account accepts a membership
invitation to ANOTHER tenant under the ACCOUNT session authority, on real PostgreSQL.

Invariants: the one-time token is the credential and decides the tenant; every refusal is no-row with nothing changed
(the token is NOT consumed by a refusal); single use under concurrency; invitation ACCEPTED + membership ACTIVE + audit
in ONE transaction; unauthorized => 22023 with 0 rows; the audit never carries the token or its hash.
"""

import hashlib
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_account_authority_postgres import AADMIT, OP, OPS, PJ, ROLES, WS, acct
from test_central_authority_postgres import ISSUER, SUB_A, SUB_B, UA, World, as_login, w

pytest_plugins = ("test_project_tenant_root_postgres",)
ACCEPT = "SELECT * FROM bam_platform.accept_membership_v1(%s,%s,%s,%s,%s,%s)"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@pytest.fixture
def member(acct: World):  # type: ignore[no-untyped-def]
    from sbam_api.tenancy.provisioning import install_membership_accept

    engine = create_engine(
        acct.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    try:
        with engine.begin() as conn:
            install_membership_accept(conn, login=WS)
    finally:
        engine.dispose()
    return acct


def _session(w: World, sid: str, sub: str = SUB_B, age: int = 5) -> None:
    """Admit an account session through the real account routine (registers the principal on first sight)."""
    with as_login(w, WS) as c:
        row = c.execute(
            AADMIT, (ISSUER, sub, sid, datetime.now(UTC) - timedelta(seconds=age), 300, 14400, True)
        ).fetchone()
        assert row[0] == "ALLOW", row


def _invite(
    w: World,
    *,
    email: str = "joiner@sbam.test",
    state: str = "PENDING",
    membership: bool = True,
    expires: timedelta = timedelta(days=7),
    roles: list[str] | None = None,
    tenant_status: str = "ACTIVE",
) -> dict[str, Any]:
    tid, iid = uuid.uuid4(), uuid.uuid4()
    token = "tok-" + uuid.uuid4().hex
    with w.root() as c:
        c.execute(
            "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES(%s,%s,%s,1)",
            (tid, f"M {tid}", tenant_status),
        )
        c.execute(
            "INSERT INTO sbam.invitations(id,tenant_id,email,roles,membership,state,token_hash,expires_at,row_version,resend_count) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,now()+%s,1,0)",
            (iid, tid, email, roles or ["sbam-fde"], membership, state, _hash(token), expires),
        )
    return {"tid": tid, "iid": iid, "token": token, "email": email}


def _accept(
    w: World,
    inv: dict[str, Any],
    *,
    sid: str = "m-sid",
    sub: str = SUB_B,
    email: str | None = None,
    token: str | None = None,
) -> list[tuple[Any, ...]]:
    with as_login(w, WS) as c:
        rows: list[tuple[Any, ...]] = c.execute(
            ACCEPT,
            (ISSUER, sub, sid, _hash(token or inv["token"]), email or inv["email"], "Joiner"),
        ).fetchall()
        return rows


def _state(w: World, inv: dict[str, Any]) -> tuple[Any, ...]:
    with w.root() as c:
        return (
            c.execute(
                "SELECT state, accepted_at, row_version FROM sbam.invitations WHERE id=%s",
                (inv["iid"],),
            ).fetchone(),
            c.execute(
                "SELECT count(*) FROM sbam.users WHERE tenant_id=%s", (inv["tid"],)
            ).fetchone(),
            c.execute(
                "SELECT count(*) FROM sbam.audit_log WHERE tenant_id=%s", (inv["tid"],)
            ).fetchone(),
        )


def test_mem01_happy_path_commits_invitation_membership_and_audit_atomically(member: World) -> None:
    _session(member, "m-sid")
    inv = _invite(member)
    rows = _accept(member, inv, email="JOINER@sbam.test")  # the address compare is case-insensitive
    assert len(rows) == 1
    iid, tid, name, roles, uid = rows[0]
    assert (iid, tid, roles) == (inv["iid"], inv["tid"], ["sbam-fde"]) and name.startswith("M ")
    with member.root() as c:
        assert c.execute(
            "SELECT state, accepted_at IS NOT NULL FROM sbam.invitations WHERE id=%s", (inv["iid"],)
        ).fetchone() == ("ACCEPTED", True)
        user = c.execute(
            "SELECT keycloak_sub, email, portal_roles, status, created_by, idp_sync_pending_at IS NOT NULL, idp_synced_roles FROM sbam.users WHERE id=%s AND tenant_id=%s",
            (uid, inv["tid"]),
        ).fetchone()
        assert user == (
            SUB_B,
            "joiner@sbam.test",
            ["sbam-fde"],
            "ACTIVE",
            f"invitation:{inv['iid']}",
            True,
            [],
        )
        audit = c.execute(
            "SELECT actor_id, action, entity_id, after::text FROM sbam.audit_log WHERE tenant_id=%s",
            (inv["tid"],),
        ).fetchall()
        assert len(audit) == 1 and audit[0][:3] == (
            f"member:{SUB_B}",
            "MEMBERSHIP_ACCEPTED",
            str(inv["iid"]),
        )
        assert inv["token"] not in audit[0][3] and _hash(inv["token"]) not in audit[0][3]
        # the account's other membership is untouched
        assert c.execute(
            "SELECT count(*) FROM sbam.users WHERE keycloak_sub=%s", (SUB_B,)
        ).fetchone() == (2,)


def test_mem02_unauthorized_callers_get_22023_zero_rows_and_the_token_is_not_consumed(
    member: World,
) -> None:
    inv = _invite(member)
    before = _state(member, inv)
    with pytest.raises(
        psycopg.errors.InvalidParameterValue
    ):  # no account session at all (never admitted)
        _accept(member, inv, sid="never-admitted")
    _session(member, "m-sid")
    with pytest.raises(
        psycopg.errors.InvalidParameterValue
    ):  # the sid belongs to SUB_B, not to the claimed subject
        _accept(member, inv, sub=SUB_A, sid="m-sid")
    with pytest.raises(psycopg.errors.InvalidParameterValue):  # unknown issuer
        with as_login(member, WS) as c:
            c.execute(
                ACCEPT,
                ("https://other/realms/x", SUB_B, "m-sid", _hash(inv["token"]), inv["email"], None),
            )
    with as_login(member, WS) as c:  # revoked session
        assert c.execute(
            "SELECT bam_platform.account_revoke_session_v1(%s,%s)", (ISSUER, "m-sid")
        ).fetchone() == (True,)
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        _accept(member, inv)
    _session(member, "m-sid-2")
    with as_login(
        member, WS
    ) as c:  # logout everywhere bumps the epoch: the captured epoch is stale
        c.execute("SELECT bam_platform.account_revoke_all_v1(%s,%s,%s)", (ISSUER, SUB_B, "m-sid-2"))
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        _accept(member, inv, sid="m-sid-2")
    assert _state(member, inv) == before  # 0 rows changed by any of them
    for bad in (
        "G" * 64,
        "",
        "a" * 63,
    ):  # malformed hash / email are refused before anything is read
        with pytest.raises(psycopg.errors.InvalidParameterValue), as_login(member, WS) as c:
            c.execute(ACCEPT, (ISSUER, SUB_B, "m-sid-3", bad, inv["email"], None))
    _session(member, "m-sid-4", age=0)  # a genuinely new sign-in after the logout-everywhere
    assert len(_accept(member, inv, sid="m-sid-4")) == 1  # the token was never consumed


def test_mem03_every_token_refusal_is_no_row_changes_nothing_and_never_consumes_the_token(
    member: World,
) -> None:
    _session(member, "m-sid")
    wrong_email = _invite(member)
    cases: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
        "wrong address": (wrong_email, {"email": "someone-else@sbam.test"}),
        "anonymous kind": (_invite(member, membership=False), {}),
        "expired": (_invite(member, expires=timedelta(seconds=-5)), {}),
        "revoked": (_invite(member, state="REVOKED"), {}),
        "consumed": (_invite(member, state="ACCEPTED"), {}),
        "tenant not active": (_invite(member, tenant_status="SUSPENDED"), {}),
        "no portal role": (_invite(member, roles=["super-admin"]), {}),
    }
    for name, (inv, kw) in cases.items():
        before = _state(member, inv)
        assert _accept(member, inv, **kw) == [], name
        assert _state(member, inv) == before, name
    assert _accept(member, wrong_email, token="never-issued-" + uuid.uuid4().hex) == []  # unknown
    assert (
        len(_accept(member, wrong_email)) == 1
    )  # the wrong-address attempt did not burn the token for the right one
    assert _accept(member, wrong_email) == []  # replay


def test_mem04_an_existing_membership_row_is_never_revived_and_the_token_survives(
    member: World,
) -> None:
    _session(member, "m-sid")
    inv = _invite(member)
    with member.root() as c:
        c.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) VALUES(gen_random_uuid(),%s,%s,ARRAY['sbam-fde'],'DEACTIVATED',1)",
            (inv["tid"], SUB_B),
        )
    before = _state(member, inv)
    assert _accept(member, inv) == []
    assert _state(member, inv) == before


def test_mem05_concurrent_accepts_have_exactly_one_winner(member: World) -> None:
    _session(member, "m-sid")
    inv = _invite(member)
    barrier = threading.Barrier(4)
    results: list[list[tuple[Any, ...]]] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            with as_login(member, WS) as c:
                barrier.wait(timeout=10)
                results.append(
                    c.execute(
                        ACCEPT, (ISSUER, SUB_B, "m-sid", _hash(inv["token"]), inv["email"], None)
                    ).fetchall()
                )
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors, errors
    assert sorted(len(r) for r in results) == [0, 0, 0, 1]
    assert _state(member, inv)[1:] == ((1,), (1,))


def test_mem06_a_failing_audit_insert_rolls_back_the_flip_and_the_membership(member: World) -> None:
    _session(member, "m-sid")
    inv = _invite(member)
    before = _state(member, inv)
    with member.root() as c:
        c.execute(
            "CREATE FUNCTION public.mem06_fail() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
            f"IF NEW.tenant_id = '{inv['tid']}'::uuid THEN RAISE EXCEPTION 'injected audit failure'; END IF; RETURN NEW; END $$"
        )
        c.execute(
            "CREATE TRIGGER mem06_fail BEFORE INSERT ON sbam.audit_log FOR EACH ROW EXECUTE FUNCTION public.mem06_fail()"
        )
    try:
        with pytest.raises(psycopg.errors.Error):
            _accept(member, inv)
        assert _state(member, inv) == before
    finally:
        with member.root() as c:
            c.execute("DROP TRIGGER IF EXISTS mem06_fail ON sbam.audit_log")
            c.execute("DROP FUNCTION IF EXISTS public.mem06_fail()")
    assert len(_accept(member, inv)) == 1  # not consumed


def test_mem07_only_the_account_login_can_execute_and_the_authorize_check_is_internal(
    member: World,
) -> None:
    inv = _invite(member)
    args = (ISSUER, SUB_B, "m-sid", _hash(inv["token"]), inv["email"], None)
    with member.as_("a_cmd") as t:  # a tenant principal
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            t.execute(ACCEPT, args)
    for login in (OPS, OP, PJ):
        with as_login(member, login) as c:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(ACCEPT, args)
    with as_login(
        member, WS
    ) as c:  # even the account login cannot call the internal check, nor read a table
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(
                "SELECT bam_platform.account_authorize_v1(%s,%s,%s)", (ISSUER, SUB_B, "m-sid")
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT * FROM sbam.invitations")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT * FROM sbam.users")
    assert _state(member, inv)[0][0] == "PENDING"


def test_mem08_the_email_must_be_the_verified_session_email_not_the_token_holders_choice(
    member: World,
) -> None:
    """A token holder whose VERIFIED email differs from the invited address gets no membership, whatever they claim
    elsewhere: the routine binds the invitation to the email argument, so the wiring must pass only the verified one.
    """
    _session(member, "m-sid")
    inv = _invite(member, email="invited@sbam.test")
    before = _state(member, inv)
    assert _accept(member, inv, email="attacker-verified@sbam.test") == []
    assert _state(member, inv) == before
    assert len(_accept(member, inv, email="invited@sbam.test")) == 1


def test_mem09_two_tokens_for_one_subject_and_tenant_race_to_exactly_one_membership(
    member: World,
) -> None:
    _session(member, "m-sid")
    first = _invite(member)
    with (
        member.root() as c
    ):  # a second live membership invitation in the SAME tenant (another address; one pending per address)
        token2, iid2 = "tok-" + uuid.uuid4().hex, uuid.uuid4()
        c.execute(
            "INSERT INTO sbam.invitations(id,tenant_id,email,roles,membership,state,token_hash,expires_at,row_version,resend_count) "
            "VALUES(%s,%s,%s,%s,true,'PENDING',%s,now()+interval '7 days',1,0)",
            (iid2, first["tid"], "second@sbam.test", ["sbam-fde"], _hash(token2)),
        )
        assert c.execute(
            "SELECT count(*) FROM pg_indexes WHERE schemaname='sbam' AND tablename='users' AND indexdef ILIKE '%UNIQUE%(tenant_id, keycloak_sub)%'"
        ).fetchone() == (1,)
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def worker(token: str, email: str) -> None:
        try:
            with as_login(member, WS) as c:
                barrier.wait(timeout=10)
                rows = c.execute(
                    ACCEPT, (ISSUER, SUB_B, "m-sid", _hash(token), first["email"], None)
                ).fetchall()
                outcomes.append("won" if rows else "none")
        except psycopg.errors.UniqueViolation:
            outcomes.append("conflict")  # the loser rolls back whole: its token is not consumed

    threads = [
        threading.Thread(target=worker, args=(t, e))
        for t, e in ((first["token"], first["email"]), (token2, "second@sbam.test"))
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert outcomes.count("won") == 1 and sorted(outcomes) in (
        ["conflict", "won"],
        ["none", "won"],
    ), outcomes
    with member.root() as c:
        assert c.execute(
            "SELECT count(*) FROM sbam.users WHERE tenant_id=%s AND keycloak_sub=%s",
            (first["tid"], SUB_B),
        ).fetchone() == (1,)
        assert c.execute(
            "SELECT count(*) FROM sbam.invitations WHERE tenant_id=%s AND state='ACCEPTED'",
            (first["tid"],),
        ).fetchone() == (1,)


def test_mem10_client_refuses_unverified_or_missing_email_before_any_database_call() -> None:
    from sbam_api.db.platform_access import accept_membership

    class Boom:
        def _call(self, *a: Any, **k: Any) -> Any:
            raise AssertionError("must not reach the database")

    for email, verified in ((None, True), ("", True), ("a@sbam.test", False)):
        assert (
            accept_membership(
                Boom(),  # type: ignore[arg-type]
                issuer=ISSUER,
                subject=SUB_B,
                sid="s",
                token_hash="a" * 64,
                verified_email=email,
                email_verified=verified,
                display_name=None,
            )
            is None
        )


def test_mem11_route_passes_only_the_verified_token_email_issuer_and_sid() -> None:
    """The route connects the guard: the email argument is the account's verified email, whatever the body says."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sbam_api.core.auth import CurrentUser, verified_identity
    from sbam_api.core.errors import install_error_handlers
    from sbam_api.invitations.config import InvitationConfig
    from sbam_api.invitations.router import db, router

    seen: list[dict[str, Any]] = []

    class Accounts:
        def _call(self, sql: str, params: dict[str, Any]) -> list[Any]:
            seen.append(params)
            return []

    app = FastAPI()
    install_error_handlers(app)
    app.include_router(router)
    app.state.platform_accounts = Accounts()
    app.state.invitation_config = InvitationConfig(accept_per_minute=10_000)
    app.state.auth = type("A", (), {"sessions": type("S", (), {"issuer": ISSUER})()})()
    account = CurrentUser(
        user_id=uuid.uuid4(),
        keycloak_sub=SUB_B,
        tenant_id=None,
        roles=frozenset(),
        email="verified@sbam.test",
        email_verified=True,
        session_id="sid-1",
    )  # type: ignore[call-arg]
    app.dependency_overrides[verified_identity] = lambda: account
    app.dependency_overrides[db] = lambda: None
    res = TestClient(app).post(
        "/memberships/accept", json={"token": "t" * 30, "email": "attacker@sbam.test"}
    )
    assert res.status_code == 422 or res.status_code == 404  # extra field forbidden / refused
    res = TestClient(app).post("/memberships/accept", json={"token": "t" * 30})
    assert res.status_code == 404
    assert (
        seen
        and seen[0]["e"] == "verified@sbam.test"
        and seen[0]["i"] == ISSUER
        and seen[0]["sid"] == "sid-1"
    )
    assert all("attacker" not in str(p) for p in seen)
