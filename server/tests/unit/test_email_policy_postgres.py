# ruff: noqa: S106, E501
"""Tenant email-domain policy on real PostgreSQL (alembic head, migration 0120): the FINAL-activation re-check in
`bam_platform.accept_invitation_v1` through the dedicated accept LOGIN, the eligibility routine itself, the
per-tenant lock and the privilege boundary.

NOT RUN where no owned scratch PostgreSQL exists (skip-gated like its siblings). The `bam_auth` routines
(`email_policy_update_v1`, `_read_v1`, `_impact_v1`, `_check_v1`, `mirror_login_v1`'s re-check, the membership
accept re-check) need the central-authority fixture and are listed in the hand-off as still UNVERIFIED.
"""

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
JOB, WS, ACC = "bam_pj_ep", "bam_ws_ep", "bam_acc_ep"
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
        pytest.skip("no owned scratch PostgreSQL (SCHEMA_CHECK_TEST_DSN)")
    name = "emailpol_" + uuid.uuid4().hex[:12]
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
    root_db: str, email_domain: str = "sbam.test", tid: uuid.UUID | None = None
) -> dict[str, Any]:
    tid, iid, uid = tid or uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    token = f"tok-ep-{uuid.uuid4().hex}"
    email = f"invitee-{uid.hex[:8]}@{email_domain}"
    with psycopg.connect(root_db, autocommit=True) as c:
        c.execute(
            "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES(%s,%s,'ACTIVE',1) ON CONFLICT DO NOTHING",
            (tid, f"EP {tid}"),
        )
        c.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,row_version) "
            "VALUES(%s,%s,%s,%s,%s,'INVITED',1)",
            (uid, tid, str(uuid.uuid4()), email, ["sbam-fde"]),
        )
        c.execute(
            "INSERT INTO sbam.invitations(id,tenant_id,email,roles,membership,state,token_hash,expires_at,row_version,resend_count) "
            "VALUES(%s,%s,%s,%s,false,'PENDING',%s,%s,1,0)",
            (iid, tid, email, ["sbam-fde"], _hash(token), NOW + timedelta(days=7)),
        )
    return {"tid": tid, "iid": iid, "uid": uid, "email": email, "token": token}


def _policy(root_db: str, tid: uuid.UUID, mode: str, domains: tuple[str, ...] = ()) -> None:
    with psycopg.connect(root_db, autocommit=True) as c:
        c.execute("DELETE FROM sbam.tenant_email_domain WHERE tenant_id=%s", (tid,))
        c.execute("DELETE FROM sbam.tenant_email_policy WHERE tenant_id=%s", (tid,))
        c.execute(
            "INSERT INTO sbam.tenant_email_policy(id,tenant_id,mode,row_version) VALUES(gen_random_uuid(),%s,%s,1)",
            (tid, mode),
        )
        for d in domains:
            c.execute(
                "INSERT INTO sbam.tenant_email_domain(id,tenant_id,domain,kind,row_version) "
                "VALUES(gen_random_uuid(),%s,%s,'company',1)",
                (tid, d),
            )


def _accept(root_db: str, token: str) -> list[tuple[Any, ...]]:
    with _as(root_db, ACC, "a") as conn:
        rows: list[tuple[Any, ...]] = conn.execute(
            "SELECT * FROM bam_platform.accept_invitation_v1(%s, %s)", (_hash(token), NOW)
        ).fetchall()
        return rows


def _state(root_db: str, s: dict[str, Any]) -> tuple[str, str]:
    with psycopg.connect(root_db, autocommit=True) as c:
        inv = c.execute("SELECT state FROM sbam.invitations WHERE id=%s", (s["iid"],)).fetchone()
        usr = c.execute("SELECT status FROM sbam.users WHERE id=%s", (s["uid"],)).fetchone()
    assert inv is not None and usr is not None
    return inv[0], usr[0]


def _eligible(root_db: str, tid: uuid.UUID, email: str | None) -> bool | None:
    with psycopg.connect(
        root_db, autocommit=True
    ) as c:  # the superuser may execute the internal routine
        row = c.execute(
            "SELECT bam_platform.email_policy_eligible_v1(%s,%s)", (tid, email)
        ).fetchone()
    assert row is not None
    return row[0]


def test_ep01_the_tables_exist_and_the_platform_denylist_ships_empty(accept_db: str) -> None:
    with psycopg.connect(accept_db, autocommit=True) as c:
        assert c.execute("SELECT count(*) FROM sbam.platform_email_policy").fetchone() == (0,)
        assert c.execute("SELECT count(*) FROM sbam.tenant_email_policy").fetchone() == (0,)


def test_ep02_no_policy_row_is_mode_any_and_the_accept_still_works(accept_db: str) -> None:
    s = _seed(accept_db)
    assert len(_accept(accept_db, s["token"])) == 1
    assert _state(accept_db, s) == ("ACCEPTED", "ACTIVE")


def test_ep03_an_excluded_domain_leaves_the_invitation_pending_with_no_signal(
    accept_db: str,
) -> None:
    s = _seed(accept_db)
    _policy(accept_db, s["tid"], "allowlist", ("other.example",))
    assert _accept(accept_db, s["token"]) == []  # the same empty answer as any refusal
    assert _state(accept_db, s) == ("PENDING", "INVITED")  # nothing consumed, nobody activated
    _policy(
        accept_db, s["tid"], "allowlist", ("sbam.test",)
    )  # re-allowed: the same token now works
    assert len(_accept(accept_db, s["token"])) == 1
    assert _state(accept_db, s) == ("ACCEPTED", "ACTIVE")


@pytest.mark.parametrize(
    "domain", ["evil-sbam.test", "sbam.test.evil.example", "sub.sbam.test", "sbam.tes"]
)
def test_ep04_only_the_exact_domain_matches(accept_db: str, domain: str) -> None:
    s = _seed(accept_db, domain)
    _policy(accept_db, s["tid"], "allowlist", ("sbam.test",))
    assert _accept(accept_db, s["token"]) == []
    assert _state(accept_db, s)[0] == "PENDING"


def test_ep05_the_platform_denylist_wins_over_mode_any_and_over_a_tenant_allow(
    accept_db: str,
) -> None:
    with psycopg.connect(accept_db, autocommit=True) as c:
        c.execute(
            "INSERT INTO sbam.platform_email_policy(domain,reason) VALUES('banned.example','test')"
        )
    try:
        a = _seed(accept_db, "banned.example")
        assert _accept(accept_db, a["token"]) == []  # mode any (no row)
        _policy(accept_db, a["tid"], "allowlist", ("banned.example",))
        assert _accept(accept_db, a["token"]) == []  # a tenant allow cannot override it
        assert _state(accept_db, a)[0] == "PENDING"
    finally:
        with psycopg.connect(accept_db, autocommit=True) as c:
            c.execute("DELETE FROM sbam.platform_email_policy")


def test_ep06_a_policy_is_per_tenant(accept_db: str) -> None:
    a, b = _seed(accept_db), _seed(accept_db)
    _policy(accept_db, a["tid"], "allowlist", ("other.example",))  # only tenant A is restricted
    assert _accept(accept_db, a["token"]) == []
    assert len(_accept(accept_db, b["token"])) == 1


def test_ep07_the_eligibility_routine_never_admits_on_doubt(accept_db: str) -> None:
    tid = uuid.uuid4()
    _seed(accept_db, tid=tid)
    for bad in (
        None,
        "",
        "no-at-sign",
        "a@",
        "a@single",
        "a@1.2.3.4",
        "a@sbam.test.",
        "a@ sbam.test",
        "a@-x.test",
        "@sbam.test",
    ):
        assert _eligible(accept_db, tid, bad) is False, bad
    assert _eligible(accept_db, tid, "a@sbam.test") is True
    assert _eligible(accept_db, tid, "A.B@SBAM.TEST") is True  # case-insensitive
    assert _eligible(accept_db, tid, "a@b@sbam.test") is True  # the text after the LAST @
    assert _eligible(accept_db, None, "a@sbam.test") is False  # type: ignore[arg-type]


def test_ep08_the_accept_login_cannot_read_the_policy_or_call_the_internal_routine(
    accept_db: str,
) -> None:
    with _as(accept_db, ACC, "a") as conn:
        for statement in (
            "SELECT * FROM sbam.tenant_email_policy",
            "SELECT * FROM sbam.tenant_email_domain",
            "SELECT * FROM sbam.platform_email_policy",
            "SELECT bam_platform.email_policy_eligible_v1(gen_random_uuid(), 'a@sbam.test')",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)  # type: ignore[call-overload]


def test_ep09_an_activation_waits_for_a_policy_change_in_flight(accept_db: str) -> None:
    """The per-tenant advisory lock: while an update holds it exclusively, an accept does not run ahead of the
    change; once the change commits the accept sees the NEW policy."""
    s = _seed(accept_db)
    updater = psycopg.connect(accept_db, autocommit=False)
    try:
        updater.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended('bam.email_policy:' || %s::text, 0))",
            (s["tid"],),
        )
        with _as(accept_db, ACC, "a") as conn:
            conn.execute("SET statement_timeout = 600")
            with pytest.raises(psycopg.errors.QueryCanceled):
                conn.execute(
                    "SELECT * FROM bam_platform.accept_invitation_v1(%s, %s)",
                    (_hash(s["token"]), NOW),
                )  # type: ignore[call-overload]
        assert _state(accept_db, s) == (
            "PENDING",
            "INVITED",
        )  # the timed-out accept changed nothing
        updater.execute(
            "INSERT INTO sbam.tenant_email_policy(id,tenant_id,mode,row_version) VALUES(gen_random_uuid(),%s,'allowlist',1)",
            (s["tid"],),
        )
        updater.commit()
    finally:
        updater.close()
    assert (
        _accept(accept_db, s["token"]) == []
    )  # the committed allowlist is empty: nobody is admitted
    assert _state(accept_db, s)[0] == "PENDING"


def test_ep10_the_routine_sources_are_pinned() -> None:
    from sbam_api.db import platform_email_policy_sql as m

    assert m.ELIGIBLE_SQL.replace("bam_platform", "X") == m.AUTH_ELIGIBLE_SQL.replace(
        "bam_auth", "X"
    )
