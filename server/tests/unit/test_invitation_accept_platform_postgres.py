# ruff: noqa: S106, S107, E501
"""bam_platform.accept_invitation_v1 on real PostgreSQL (alembic head) through the dedicated accept LOGIN."""

import hashlib
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.provisioning import (
    install_barriers,
    install_invitation_accept,
    install_platform_interface,
)
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import DSN, migrate

pytest_plugins = ("test_project_tenant_root_postgres",)
JOB, WS, ACC = "bam_pj_acc", "bam_ws_acc", "bam_acc_rt"
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _as(root_db: str, login: str, password: str) -> Any:
    base: dict[str, Any] = dict(psycopg.conninfo.conninfo_to_dict(root_db))
    base.update(user=login, password=password)
    return psycopg.connect(autocommit=True, **base)


@pytest.fixture(scope="module")
def accept_db() -> Iterator[str]:
    """One database for the module, migrated to head, with the platform + accept interface installed ONCE.
    Platform roles are cluster-wide: this module must run in a fresh cluster (its own DSN)."""
    if DSN is None:
        pytest.skip("no owned scratch PostgreSQL")
    name = "accept_" + uuid.uuid4().hex[:12]
    with psycopg.connect(DSN, autocommit=True) as admin:
        # Platform roles are CLUSTER-wide. Refuse to run over a cluster that already has them (DuplicateObject),
        # and drop exactly the roles this module created at teardown, so other suites still see a clean cluster.
        clash = admin.execute(
            "SELECT rolname FROM pg_roles WHERE rolname=ANY(%s)",
            ([JOB, WS, ACC, "bam_platform_owner"],),
        ).fetchall()
        assert (
            not clash
        ), f"platform roles already exist in this cluster: {clash}; run in a fresh cluster"
        admin.execute(f'CREATE DATABASE "{name}"')
    url = make_url(DSN).set(database=name).render_as_string(hide_password=False)
    migrate(url, "upgrade", "head")
    engine = create_engine(
        url.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    guard_created = False
    with psycopg.connect(url, autocommit=True) as root:
        if not root.execute("SELECT 1 FROM pg_roles WHERE rolname='bam_guard_owner'").fetchone():
            root.execute("CREATE ROLE bam_guard_owner NOLOGIN NOSUPERUSER NOBYPASSRLS")
            guard_created = True
    with engine.begin() as conn:
        install_registry(conn)
        install_barriers(conn)
        install_platform_interface(
            conn, job_login=JOB, password="j", workspace_login=WS, workspace_password="w"
        )
        install_invitation_accept(conn, login=ACC, password="a")
    engine.dispose()
    try:
        yield url
    finally:
        with psycopg.connect(DSN, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            for role in (
                ACC,
                WS,
                JOB,
                "bam_platform_owner",
                *(["bam_guard_owner"] if guard_created else []),
            ):
                admin.execute(f'DROP ROLE IF EXISTS "{role}"')


def _seed(
    root_db: str,
    state: str = "PENDING",
    expires: timedelta = timedelta(days=7),
    membership: bool = False,
    token: str = "tok-live-0001",
) -> dict[str, Any]:
    tid, iid, uid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    token = f"{token}-{uuid.uuid4().hex}"  # token hashes are unique in the shared module database
    email = f"invitee-{uid.hex[:8]}@sbam.test"
    with psycopg.connect(root_db, autocommit=True) as c:
        c.execute(
            "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES(%s,%s,'ACTIVE',1)",
            (tid, f"Acc {tid}"),
        )
        c.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,row_version) "
            "VALUES(%s,%s,%s,%s,%s,'INVITED',1)",
            (uid, tid, str(uuid.uuid4()), email, ["sbam-fde"]),
        )
        c.execute(
            "INSERT INTO sbam.invitations(id,tenant_id,email,roles,membership,state,token_hash,expires_at,row_version,resend_count) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,1,0)",
            (
                iid,
                tid,
                email,
                ["sbam-fde"],
                membership,
                state,
                _hash(token),
                NOW + expires if expires is not None else NOW + timedelta(days=7),
            ),
        )
    return {"tid": tid, "iid": iid, "uid": uid, "email": email, "token": token}


def _accept(root_db: str, token_hash: str, now: datetime = NOW) -> list[tuple[Any, ...]]:
    with _as(root_db, ACC, "a") as conn:
        rows: list[tuple[Any, ...]] = conn.execute(
            "SELECT * FROM bam_platform.accept_invitation_v1(%s, %s)", (token_hash, now)
        ).fetchall()
        return rows


def test_acc01_accept_moves_pending_to_accepted_activates_user_and_audits(accept_db: str) -> None:
    s = _seed(accept_db)
    rows = _accept(accept_db, _hash(s["token"]))
    assert rows == [(s["iid"], s["tid"], ["sbam-fde"])]
    with psycopg.connect(accept_db, autocommit=True) as c:
        assert c.execute(
            "SELECT state FROM sbam.invitations WHERE id=%s", (s["iid"],)
        ).fetchone() == ("ACCEPTED",)
        assert c.execute("SELECT status FROM sbam.users WHERE id=%s", (s["uid"],)).fetchone() == (
            "ACTIVE",
        )
        assert c.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE tenant_id=%s AND action='INVITATION_ACCEPTED' AND entity_id=%s",
            (s["tid"], str(s["iid"])),
        ).fetchone() == (1,)


def test_acc02_replay_and_refusals_return_no_row(accept_db: str) -> None:
    s = _seed(accept_db)
    assert len(_accept(accept_db, _hash(s["token"]))) == 1
    assert _accept(accept_db, _hash(s["token"])) == []  # replay: already ACCEPTED
    assert _accept(accept_db, _hash("never-issued-token")) == []  # unknown
    revoked = _seed(accept_db, state="REVOKED", token="tok-revoked-01")
    assert _accept(accept_db, _hash(revoked["token"])) == []
    member = _seed(accept_db, membership=True, token="tok-member-01")
    assert (
        _accept(accept_db, _hash(member["token"])) == []
    )  # a membership token never accepts an account
    with psycopg.connect(accept_db, autocommit=True) as c:
        assert c.execute(
            "SELECT state FROM sbam.invitations WHERE id=%s", (revoked["iid"],)
        ).fetchone() == ("REVOKED",)
        assert c.execute(
            "SELECT status FROM sbam.users WHERE id=%s", (revoked["uid"],)
        ).fetchone() == ("INVITED",)


def test_acc03_expired_pending_is_flipped_to_expired_with_audit_and_no_row(accept_db: str) -> None:
    s = _seed(accept_db, expires=timedelta(seconds=-1), token="tok-expired-01")
    assert _accept(accept_db, _hash(s["token"])) == []
    with psycopg.connect(accept_db, autocommit=True) as c:
        assert c.execute(
            "SELECT state FROM sbam.invitations WHERE id=%s", (s["iid"],)
        ).fetchone() == ("EXPIRED",)
        assert c.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action='INVITATION_EXPIRED' AND entity_id=%s",
            (str(s["iid"]),),
        ).fetchone() == (1,)
        assert c.execute("SELECT status FROM sbam.users WHERE id=%s", (s["uid"],)).fetchone() == (
            "INVITED",
        )


def test_acc04_non_hex_hash_refused_with_22023(accept_db: str) -> None:
    for bad in ("G" * 64, "A" * 64, "a" * 63, "", "x" * 65):
        with _as(accept_db, ACC, "a") as conn:
            with pytest.raises(psycopg.errors.InvalidParameterValue):
                conn.execute("SELECT * FROM bam_platform.accept_invitation_v1(%s, %s)", (bad, NOW))
    with _as(accept_db, ACC, "a") as conn:
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            conn.execute("SELECT * FROM bam_platform.accept_invitation_v1(NULL, %s)", (NOW,))


def test_acc05_other_logins_have_no_execute_and_the_accept_login_no_table_access(
    accept_db: str,
) -> None:
    s = _seed(accept_db)
    with _as(accept_db, WS, "w") as ws:  # the workspace login has EXECUTE on its own routine only
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            ws.execute(
                "SELECT * FROM bam_platform.accept_invitation_v1(%s, %s)", (_hash(s["token"]), NOW)
            )
    with _as(accept_db, JOB, "j") as job:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            job.execute(
                "SELECT * FROM bam_platform.accept_invitation_v1(%s, %s)", (_hash(s["token"]), NOW)
            )
    with _as(accept_db, ACC, "a") as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT state FROM sbam.invitations")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT * FROM sbam.users")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT bam_platform.last_audit_written_v1('x')")
    # the accept routine itself is still the only thing the accept login can run (the token is not consumed here)
    assert _accept(accept_db, _hash(s["token"])) != []


def test_acc06_concurrent_accepts_of_one_token_have_exactly_one_winner(accept_db: str) -> None:
    """Single use is decided by the row lock + state check in the routine: 4 connections (the accept LOGIN is limited to 4) racing one token
    produce exactly one returned row, one ACCEPTED flip and one audit row."""
    import threading

    s = _seed(accept_db, token="tok-race-0001")
    h = _hash(s["token"])
    barrier = threading.Barrier(4)
    results: list[list[tuple[Any, ...]]] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            with _as(accept_db, ACC, "a") as conn:
                barrier.wait(timeout=10)
                results.append(
                    conn.execute(
                        "SELECT * FROM bam_platform.accept_invitation_v1(%s, %s)", (h, NOW)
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
    assert sorted(len(r) for r in results) == [0] * 3 + [1]
    with psycopg.connect(accept_db, autocommit=True) as c:
        assert c.execute(
            "SELECT state, row_version FROM sbam.invitations WHERE id=%s", (s["iid"],)
        ).fetchone() == ("ACCEPTED", 2)
        assert c.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action='INVITATION_ACCEPTED' AND entity_id=%s",
            (str(s["iid"]),),
        ).fetchone() == (1,)


def test_acc07_accept_is_atomic_a_failing_audit_insert_rolls_back_the_flip_and_the_activation(
    accept_db: str,
) -> None:
    """Invitation ACCEPTED + user ACTIVE + audit are ONE transaction: if the audit insert fails, nothing is
    consumed (the token stays usable) and the invited mirror row stays INVITED."""
    s = _seed(accept_db, token="tok-atomic-01")
    with psycopg.connect(accept_db, autocommit=True) as c:
        c.execute(
            "CREATE FUNCTION public.acc07_fail() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
            "IF NEW.tenant_id = '"
            + str(s["tid"])
            + "'::uuid THEN RAISE EXCEPTION 'injected audit failure'; END IF; "
            "RETURN NEW; END $$"
        )
        c.execute(
            "CREATE TRIGGER acc07_fail BEFORE INSERT ON sbam.audit_log FOR EACH ROW EXECUTE FUNCTION public.acc07_fail()"
        )
    try:
        with _as(accept_db, ACC, "a") as conn:
            with pytest.raises(psycopg.errors.Error):
                conn.execute(
                    "SELECT * FROM bam_platform.accept_invitation_v1(%s, %s)",
                    (_hash(s["token"]), NOW),
                )
        with psycopg.connect(accept_db, autocommit=True) as c:
            assert c.execute(
                "SELECT state, accepted_at FROM sbam.invitations WHERE id=%s", (s["iid"],)
            ).fetchone() == ("PENDING", None)
            assert c.execute(
                "SELECT status FROM sbam.users WHERE id=%s", (s["uid"],)
            ).fetchone() == ("INVITED",)
    finally:
        with psycopg.connect(accept_db, autocommit=True) as c:
            c.execute("DROP TRIGGER IF EXISTS acc07_fail ON sbam.audit_log")
            c.execute("DROP FUNCTION IF EXISTS public.acc07_fail()")
    assert len(_accept(accept_db, _hash(s["token"]))) == 1  # not consumed by the failed attempt


def test_acc08_audit_never_carries_the_token_or_its_hash(accept_db: str) -> None:
    s = _seed(accept_db, token="tok-audit-0001")
    assert len(_accept(accept_db, _hash(s["token"]))) == 1
    with psycopg.connect(accept_db, autocommit=True) as c:
        rows = c.execute(
            "SELECT actor_id, entity_id, correlation_id, after::text FROM sbam.audit_log WHERE tenant_id=%s",
            (s["tid"],),
        ).fetchall()
    assert rows
    blob = " ".join(" ".join(map(str, r)) for r in rows)
    assert s["token"] not in blob and _hash(s["token"]) not in blob


def _routed_client(accept_db: str) -> Any:
    """The REAL invitations router, error handlers and `PlatformInvitations` client over the real accept LOGIN."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sbam_api.core.errors import install_error_handlers
    from sbam_api.db.platform_access import PlatformInvitations
    from sbam_api.invitations.config import InvitationConfig
    from sbam_api.invitations.router import router

    url = make_url(accept_db).set(drivername="postgresql+psycopg", username=ACC, password="a")
    engine = create_engine(url, poolclass=NullPool)
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(router, prefix="/api/v1")
    app.state.platform_invitations = PlatformInvitations(engine)
    app.state.invitation_config = InvitationConfig(accept_per_minute=10_000)
    return TestClient(app)


def _snapshot(root_db: str, tid: Any) -> tuple[Any, ...]:
    with psycopg.connect(root_db, autocommit=True) as c:
        return (
            c.execute(
                "SELECT id, state, row_version FROM sbam.invitations WHERE tenant_id=%s ORDER BY id",
                (tid,),
            ).fetchall(),
            c.execute(
                "SELECT id, status, row_version FROM sbam.users WHERE tenant_id=%s ORDER BY id",
                (tid,),
            ).fetchall(),
            c.execute("SELECT count(*) FROM sbam.audit_log WHERE tenant_id=%s", (tid,)).fetchone(),
        )


def test_acc09_router_answers_one_identical_404_for_every_refusal_and_changes_nothing(
    accept_db: str,
) -> None:
    """Through the real route and the real routine: unknown, malformed, replayed, revoked, membership and expired
    tokens all answer the same status and body (bar the correlation id); the refusals consume nothing.
    """
    client = _routed_client(accept_db)
    revoked = _seed(accept_db, state="REVOKED", token="tok-revoked-r1")
    membership = _seed(accept_db, membership=True, token="tok-member-r1")
    # an expiry in the real past: the routine is called with the route's own clock (now())
    expired = _seed(accept_db, expires=timedelta(days=-3650), token="tok-expired-r1")
    live = _seed(accept_db, expires=timedelta(days=3650), token="tok-live-r1")
    before = {
        name: _snapshot(accept_db, row["tid"])
        for name, row in (("revoked", revoked), ("membership", membership))
    }

    def post(token: str) -> Any:
        return client.post("/api/v1/invitations/accept", json={"token": token})

    refused = {
        "unknown": post("never-issued-token-" + uuid.uuid4().hex),
        "revoked": post(revoked["token"]),
        "membership": post(membership["token"]),
        "expired": post(expired["token"]),
        "malformed": client.post("/api/v1/invitations/accept", content=b"not json"),
        "short": client.post("/api/v1/invitations/accept", json={"token": "short"}),
    }
    shapes = {
        name: (
            res.status_code,
            sorted((k, v) for k, v in res.json().items() if k != "correlation_id"),
        )
        for name, res in refused.items()
    }
    assert {s[0] for s in shapes.values()} == {404}
    assert len({repr(s) for s in shapes.values()}) == 1, shapes
    for token in (revoked["token"], membership["token"], expired["token"]):
        assert token not in refused["unknown"].text
    assert {
        name: _snapshot(accept_db, row["tid"])
        for name, row in (("revoked", revoked), ("membership", membership))
    } == before
    # the expired row is flipped by its own token (documented routine behaviour), nothing else of it changes
    with psycopg.connect(accept_db, autocommit=True) as c:
        assert c.execute(
            "SELECT state FROM sbam.invitations WHERE id=%s", (expired["iid"],)
        ).fetchone() == ("EXPIRED",)
        assert c.execute(
            "SELECT status FROM sbam.users WHERE id=%s", (expired["uid"],)
        ).fetchone() == ("INVITED",)
    # the live token still works once, then it is the same 404 as every other refusal
    ok = post(live["token"])
    assert ok.status_code == 200 and ok.json()["state"] == "ACCEPTED"
    again = post(live["token"])
    assert (
        again.status_code,
        sorted((k, v) for k, v in again.json().items() if k != "correlation_id"),
    ) == shapes["unknown"]
    assert live["token"] not in ok.text + again.text
