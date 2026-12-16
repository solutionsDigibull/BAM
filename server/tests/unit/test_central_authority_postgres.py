# ruff: noqa: S106, S608, E501, RUF100
"""Central authority SQL core on real PostgreSQL through REAL restricted tenant LOGINs (owned fixture).

Covers: first-sight registration, admission evaluation against current central state, tenant binding
(a login can only ever act for its own tenant), no raw DML on authority tables, joined hold with a real
two-connection revocation race, logout (family) and logout-everywhere (principal epoch), idle/absolute
expiry, deactivated users, unregistered issuers, and argument bounds.
"""

import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_api.tenancy.provisioning import (
    install_barriers,
    install_central_authority,
    provision_principal,
)
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import DSN, migrate

pytest_plugins = ("test_project_tenant_root_postgres",)
A, B = uuid.uuid4(), uuid.uuid4()
UA, UB = uuid.uuid4(), uuid.uuid4()
ISSUER = "https://kc.example/realms/bullm"
SUB_A, SUB_B = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
ADMIT = "SELECT * FROM bam_auth.admit_session_v1(%s,%s,%s,%s,%s,%s::timestamptz,%s,%s,%s)"
ROLES = ("bam_guard_owner", "bam_auth_owner")

__all__ = [
    "DSN",
    "ISSUER",
    "SUB_A",
    "SUB_B",
    "UA",
    "UB",
    "A",
    "B",
    "World",
    "as_login",
    "op",
    "w",
    "w_root",
]


class World:
    def __init__(self, db: str, logins: dict[str, str]) -> None:
        self.db, self.logins = db, logins

    def root(self) -> Any:
        return psycopg.connect(self.db, autocommit=True)

    def as_(self, who: str, autocommit: bool = False) -> Any:
        base: dict[str, Any] = dict(psycopg.conninfo.conninfo_to_dict(self.db))
        base.update(user=self.logins[who])
        return psycopg.connect(autocommit=autocommit, **base)

    def admit(
        self,
        who: str,
        sub: str,
        user: uuid.UUID,
        sid: str,
        *,
        human: bool = True,
        auth_age: int = 5,
        idle: int = 1800,
        absolute: int = 36000,
    ) -> tuple[str, str | None]:
        with self.as_(who) as c:
            row = c.execute(
                ADMIT,
                (
                    ISSUER,
                    sub,
                    sid,
                    "sbam-fde",
                    user,
                    datetime.now(UTC) - timedelta(seconds=auth_age),
                    idle,
                    absolute,
                    human,
                ),
            ).fetchone()
            c.commit()  # an ALLOW and a DENY both persist their state
        assert row is not None
        return row[0], row[1]


@pytest.fixture
def w(root_db: str):  # type: ignore[no-untyped-def]
    assert DSN is not None
    migrate(root_db, "upgrade", "head")
    with psycopg.connect(DSN, autocommit=True) as root:
        for role in ROLES:
            assert not root.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone()
        root.execute("CREATE ROLE bam_guard_owner NOLOGIN NOSUPERUSER NOBYPASSRLS")
    engine = create_engine(
        root_db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    logins: dict[str, str] = {}
    try:
        with engine.begin() as conn:
            install_registry(conn)
            conn.exec_driver_sql(
                "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES "
                f"('{A}','A','ACTIVE',1),('{B}','B','ACTIVE',1)"
            )
            for tenant, user, sub in ((A, UA, SUB_A), (B, UB, SUB_B)):
                conn.exec_driver_sql(
                    "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) "
                    f"VALUES('{user}','{tenant}','{sub}',ARRAY['sbam-fde'],'ACTIVE',1)"
                )
            install_barriers(conn)
            install_central_authority(conn)
            for key, tenant, purpose in (
                ("a_cmd", A, PrincipalPurpose.COMMAND),
                ("a_read", A, PrincipalPurpose.READ),
                ("b_cmd", B, PrincipalPurpose.COMMAND),
            ):
                binding, _ = provision_principal(
                    conn,
                    tenant_id=tenant,
                    purpose=purpose,
                    generation=1,
                    database=str(psycopg.conninfo.conninfo_to_dict(root_db)["dbname"]),
                    valid_until=datetime.now(UTC) + timedelta(hours=2),
                    operation_id=uuid.uuid4(),
                )
                logins[key] = binding.login
        with psycopg.connect(root_db, autocommit=True) as c:  # the operator registers the issuer
            aud = uuid.uuid4()
            c.execute(
                "INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,correlation_id) "
                "VALUES(%s,'op','ISSUER_REGISTERED','issuer','t')",
                (aud,),
            )
            c.execute(
                "INSERT INTO sbam.identity_issuers(issuer_id,issuer_uri,config_version,client_policy_ref,"
                "lifecycle,audit_id,created_at,updated_at,row_version) VALUES(gen_random_uuid(),%s,1,"
                "'p','ACTIVE',%s,now(),now(),1)",
                (ISSUER, aud),
            )
        yield World(root_db, logins)
    finally:
        engine.dispose()
        with psycopg.connect(root_db, autocommit=True) as c:
            for role in (*ROLES, *logins.values()):
                c.execute(f'DROP OWNED BY "{role}" CASCADE')
        with psycopg.connect(DSN, autocommit=True) as root:
            for role in (*ROLES, *logins.values()):
                root.execute(f'DROP ROLE IF EXISTS "{role}"')


def count(w: World, sql: str) -> int:
    with w.root() as c:
        row = c.execute(sql).fetchone()
        assert row is not None
        return int(row[0])


def test_ca_pg01_first_sight_registers_everything_and_allows(w: World) -> None:
    assert w.admit("a_cmd", SUB_A, UA, "sid-1") == ("ALLOW", None)
    for table in (
        "global_principals",
        "principal_identities",
        "global_session_families",
        "tenant_principal_bindings",
        "customer_session_admissions",
        "customer_session_leases",
    ):
        assert count(w, f"SELECT count(*) FROM sbam.{table}") == 1, table
    assert w.admit("a_cmd", SUB_A, UA, "sid-1") == ("ALLOW", None)  # idempotent, no duplicates
    assert count(w, "SELECT count(*) FROM sbam.customer_session_admissions") == 1
    assert count(w, "SELECT count(*) FROM sbam.audit_log WHERE action='PRINCIPAL_REGISTERED'") == 1


def test_ca_pg02_a_login_acts_for_its_own_tenant_only(w: World) -> None:
    # tenant A's login presents tenant B's user: the barrier hides that row, so there is no grant
    assert w.admit("a_cmd", SUB_B, UB, "sid-x") == ("DENY", "no_current_grant")
    assert count(w, "SELECT count(*) FROM sbam.customer_session_admissions") == 0
    # and a user whose row exists but whose subject differs is refused too
    assert w.admit("a_cmd", SUB_B, UA, "sid-y") == ("DENY", "no_current_grant")


def test_ca_pg03_unregistered_issuer_and_bad_arguments_are_refused(w: World) -> None:
    with w.as_("a_cmd") as c:
        row = c.execute(
            ADMIT, ("https://evil.example/r", SUB_A, "s", "c", UA, datetime.now(UTC), 60, 60, True)
        ).fetchone()
        assert row is not None and row[:2] == ("DENY", "no_current_grant")
        for bad in (
            (ISSUER, "", "s", "c", UA, datetime.now(UTC), 60, 60, True),
            (ISSUER, SUB_A, "s", "c", UA, datetime.now(UTC), 0, 60, True),
            (ISSUER, SUB_A, "s", "c", UA, datetime.now(UTC), 100, 50, True),
            (ISSUER, SUB_A, "s", "c", UA, datetime.now(UTC), 60, 90000, True),
        ):
            c.rollback()
            with pytest.raises(psycopg.errors.Error) as e:
                c.execute(ADMIT, bad)
            assert e.value.sqlstate == "SBAUT"


def test_ca_pg04_no_raw_dml_on_authority_tables_for_any_runtime_login(w: World) -> None:
    for who in ("a_cmd", "a_read", "b_cmd"):
        with w.as_(who, autocommit=True) as c:
            for sql in (
                "SELECT * FROM sbam.global_principals",
                "UPDATE sbam.global_principals SET row_version=1",
                "INSERT INTO sbam.global_session_families(family_id) VALUES(gen_random_uuid())",
                "SELECT * FROM sbam.customer_session_leases",
                "DELETE FROM sbam.customer_session_admissions",
                "SELECT * FROM sbam.customer_session_admissions",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    c.execute(sql)
    with psycopg.connect(w.db, autocommit=True) as root:
        public = root.execute(
            "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
            "WHERE n.nspname='bam_auth' AND has_function_privilege('public',p.oid,'EXECUTE')"
        ).fetchone()
        assert public == (0,)


def test_ca_pg05_idle_and_absolute_expiry_persist_a_terminal_state(w: World) -> None:
    assert w.admit("a_cmd", SUB_A, UA, "sid-idle", idle=60, absolute=3600)[0] == "ALLOW"
    with w.root() as c:
        c.execute(
            "UPDATE sbam.customer_session_leases SET last_interactive_at=now()-interval '2 minutes',"
            "initial_auth_at=now()-interval '3 minutes', created_at=now()-interval '3 minutes'"
        )
    assert w.admit("a_cmd", SUB_A, UA, "sid-idle", idle=60, absolute=3600) == (
        "DENY",
        "idle_expired",
    )
    assert w.admit("a_cmd", SUB_A, UA, "sid-idle", idle=60, absolute=3600) == (
        "DENY",
        "admission_revoked",
    )
    assert w.admit("a_cmd", SUB_A, UA, "sid-abs", idle=1800, absolute=1800)[0] == "ALLOW"
    with w.root() as c:
        c.execute(
            "UPDATE sbam.customer_session_leases SET initial_auth_at=now()-interval '40 minutes',"
            "created_at=now()-interval '40 minutes' WHERE context_key='tenant' AND NOT revoked"
        )
    assert w.admit("a_cmd", SUB_A, UA, "sid-abs", idle=1800, absolute=1800) == (
        "DENY",
        "absolute_expired",
    )


def test_ca_pg06_background_polling_does_not_extend_idle(w: World) -> None:
    w.admit("a_cmd", SUB_A, UA, "sid-bg")
    with w.root() as c:
        c.execute(
            "UPDATE sbam.customer_session_leases SET created_at=now()-interval '11 minutes',"
            "initial_auth_at=now()-interval '11 minutes',last_interactive_at=now()-interval '10 minutes',"
            "observed_at=now()-interval '10 minutes'"
        )
        before = c.execute(
            "SELECT last_interactive_at FROM sbam.customer_session_leases"
        ).fetchone()
    assert w.admit("a_cmd", SUB_A, UA, "sid-bg", human=False)[0] == "ALLOW"
    with w.root() as c:
        assert (
            c.execute("SELECT last_interactive_at FROM sbam.customer_session_leases").fetchone()
            == before
        )
    assert w.admit("a_cmd", SUB_A, UA, "sid-bg", human=True)[0] == "ALLOW"
    with w.root() as c:
        assert (
            c.execute("SELECT last_interactive_at FROM sbam.customer_session_leases").fetchone()
            != before
        )


def test_ca_pg07_a_deactivated_user_is_denied_immediately(w: World) -> None:
    assert w.admit("a_cmd", SUB_A, UA, "sid-d")[0] == "ALLOW"
    with w.root() as c:
        c.execute("UPDATE sbam.users SET status='DEACTIVATED' WHERE id=%s", (UA,))
    assert w.admit("a_cmd", SUB_A, UA, "sid-d") == ("DENY", "no_current_grant")
    with w.as_("a_cmd") as c, pytest.raises(psycopg.errors.Error) as e:
        c.execute("SELECT bam_auth.hold_central_v1(%s,%s,%s)", (ISSUER, SUB_A, "sid-d"))
        c.execute("SELECT bam_auth.hold_lease_v1(%s,%s,%s,%s)", (ISSUER, SUB_A, "sid-d", UA))
    assert e.value.sqlstate == "SBAUT"


def hold(w: World, who: str, sub: str, user: uuid.UUID, sid: str) -> Any:
    c = w.as_(who)
    c.execute("SELECT bam_auth.hold_central_v1(%s,%s,%s)", (ISSUER, sub, sid))
    c.execute("SELECT bam_auth.hold_lease_v1(%s,%s,%s,%s)", (ISSUER, sub, sid, user))
    return c


def test_ca_pg08_a_joined_hold_blocks_revocation_until_commit_and_stale_authority_refuses(
    w: World,
) -> None:
    w.admit("a_cmd", SUB_A, UA, "sid-race")
    writer = hold(w, "a_cmd", SUB_A, UA, "sid-race")  # business transaction holding authority
    done: dict[str, Any] = {}

    def revoke() -> None:
        with w.as_("a_cmd") as c:
            t0 = time.monotonic()
            done["ok"] = c.execute(
                "SELECT bam_auth.revoke_session_v1(%s,%s)", (ISSUER, "sid-race")
            ).fetchone()
            c.commit()
            done["waited"] = time.monotonic() - t0

    th = threading.Thread(target=revoke)
    th.start()
    time.sleep(1.5)
    assert th.is_alive(), "the revocation must WAIT for the in-flight joined writer"
    writer.commit()  # the write commits under authority that was held to commit
    th.join(10)
    assert done["ok"] == (True,) and done["waited"] >= 1.4
    writer.close()
    with pytest.raises(psycopg.errors.Error) as e, w.as_("a_cmd") as c2:
        c2.execute("SELECT bam_auth.hold_central_v1(%s,%s,%s)", (ISSUER, SUB_A, "sid-race"))
    assert e.value.sqlstate == "SBAUT"
    assert w.admit("a_cmd", SUB_A, UA, "sid-race")[0] == "DENY"


def test_ca_pg09_revocation_that_wins_the_race_makes_the_writer_refuse(w: World) -> None:
    w.admit("a_cmd", SUB_A, UA, "sid-win")
    with w.as_("a_cmd") as rv:
        assert rv.execute(
            "SELECT bam_auth.revoke_session_v1(%s,%s)", (ISSUER, "sid-win")
        ).fetchone() == (True,)
        rv.commit()
    with pytest.raises(psycopg.errors.Error) as e:
        hold(w, "a_cmd", SUB_A, UA, "sid-win")
    assert e.value.sqlstate == "SBAUT"


def test_ca_pg10_logout_all_kills_every_session_of_the_account_in_one_epoch_bump(w: World) -> None:
    for sid in ("s1", "s2", "s3"):
        assert w.admit("a_cmd", SUB_A, UA, sid)[0] == "ALLOW"
    with w.as_("a_cmd") as c:
        assert c.execute(
            "SELECT bam_auth.revoke_all_v1(%s,%s,%s)", (ISSUER, SUB_A, "s1")
        ).fetchone() == (2,)
        c.commit()
    for sid in ("s1", "s2", "s3"):
        assert w.admit("a_cmd", SUB_A, UA, sid)[0] == "DENY", sid
    # A pre-logout token (auth_age=5, the default) carrying a NEW sid is now a stale authentication:
    # logout-everywhere advanced the principal's auth horizon past it.
    assert w.admit("a_cmd", SUB_A, UA, "stale-new-sid")[:2] == ("DENY", "stale_authentication")
    # A genuinely fresh Keycloak authentication (real time elapsed, auth_time after the horizon)
    # signs in again.
    time.sleep(1.1)
    assert w.admit("a_cmd", SUB_A, UA, "fresh-sign-in", auth_age=0) == ("ALLOW", None)
    assert count(w, "SELECT principal_security_epoch FROM sbam.global_principals") == 2


def test_ca_pg11_a_login_cannot_revoke_a_session_it_does_not_own(w: World) -> None:
    w.admit("a_cmd", SUB_A, UA, "sid-a")
    with w.as_("b_cmd") as c:  # tenant B has no admission for this sid
        assert c.execute(
            "SELECT bam_auth.revoke_session_v1(%s,%s)", (ISSUER, "sid-a")
        ).fetchone() == (False,)
        c.commit()
        with pytest.raises(psycopg.errors.Error) as e:
            c.execute("SELECT bam_auth.revoke_all_v1(%s,%s,%s)", (ISSUER, SUB_A, "sid-a"))
        assert e.value.sqlstate == "SBAUT"
    assert w.admit("a_cmd", SUB_A, UA, "sid-a")[0] == "ALLOW"


def test_ca_pg12_the_central_triggers_still_refuse_tampering_by_a_session_owner(w: World) -> None:
    w.admit("a_cmd", SUB_A, UA, "sid-t")
    with w.root() as c, pytest.raises(psycopg.errors.Error) as e:
        c.execute(
            "UPDATE sbam.global_principals SET principal_security_epoch=principal_security_epoch+5"
        )
    assert e.value.sqlstate == "SBSEC"


def test_ca_pg13_retiring_a_binding_kills_old_sessions_even_after_reactivation(w: World) -> None:
    assert w.admit("a_cmd", SUB_A, UA, "sid-old")[0] == "ALLOW"
    with w.as_("a_cmd") as c:
        assert c.execute(
            "SELECT bam_auth.retire_binding_v1(%s,%s)", (SUB_A, "deactivated")
        ).fetchone() == (1,)
        assert c.execute(
            "SELECT bam_auth.retire_binding_v1(%s,%s)", ("nobody", "x")
        ).fetchone() == (0,)
        c.commit()
    assert w.admit("a_cmd", SUB_A, UA, "sid-old") == ("DENY", "binding_changed")  # reactivated user
    assert w.admit("a_cmd", SUB_A, UA, "sid-new") == ("ALLOW", None)  # a new sign-in works
    with w.as_("b_cmd") as c:  # another tenant cannot retire this tenant's binding
        assert c.execute("SELECT bam_auth.retire_binding_v1(%s,%s)", (SUB_A, "x")).fetchone() == (
            0,
        )
        c.commit()
    assert w.admit("a_cmd", SUB_A, UA, "sid-new") == ("ALLOW", None)


def test_ca_pg14_logout_horizon_blocks_stale_new_families_and_is_monotonic(w: World) -> None:
    """Logout-everywhere advances an authentication-invalidation horizon. A NEW session family (new
    sid) whose trusted, issuer-verified auth_time predates it is a stale authentication and is
    refused even though the sid is new (epoch-only enforcement would admit it). Same-second ties go
    to the logout (auth_time is second-precision, the horizon sub-second). The horizon is monotonic.
    """
    assert w.admit("a_cmd", SUB_A, UA, "h-s1")[0] == "ALLOW"
    with w.as_("a_cmd") as c:
        c.execute("SELECT bam_auth.revoke_all_v1(%s,%s,%s)", (ISSUER, SUB_A, "h-s1"))
        c.commit()
    with w.root() as r:
        horizon = r.execute(
            "SELECT g.auth_valid_after FROM sbam.global_principals g "
            "JOIN sbam.principal_identities p USING (principal_id) WHERE p.subject=%s",
            (SUB_A,),
        ).fetchone()[0]
    assert horizon.year > 2000  # the logout actually advanced it from the to_timestamp(0) default

    def admit_at(sid: str, auth_time: datetime) -> tuple[str, str | None]:
        with w.as_("a_cmd") as c:
            row = c.execute(
                ADMIT, (ISSUER, SUB_A, sid, "sbam-fde", UA, auth_time, 1800, 36000, True)
            ).fetchone()
            c.commit()
        assert row is not None
        return (row[0], row[1])

    # authenticated a whole second BEFORE the logout: a stale new sid is refused
    assert admit_at("h-stale", horizon - timedelta(seconds=1)) == ("DENY", "stale_authentication")
    # same wall-clock second as the logout (floored to the second, < the sub-second horizon): logout wins
    assert admit_at("h-same", horizon.replace(microsecond=0)) == ("DENY", "stale_authentication")
    # a genuinely fresh authentication strictly after the horizon (real time elapsed) signs in
    time.sleep(1.1)
    assert admit_at("h-fresh", datetime.now(UTC)) == ("ALLOW", None)
    # a caller-forged future auth_time beyond skew tolerance is refused, never treated as fresh
    assert admit_at("h-future", datetime.now(UTC) + timedelta(minutes=5))[0] == "DENY"
    # the horizon never regresses: a direct owner UPDATE moving it backward is refused by the guard
    with w.root() as r:
        try:
            r.execute(
                "UPDATE sbam.global_principals SET auth_valid_after=to_timestamp(0),"
                "updated_at=clock_timestamp(),row_version=row_version+1 "
                "WHERE principal_id=(SELECT principal_id FROM sbam.principal_identities WHERE subject=%s)",
                (SUB_A,),
            )
            raise AssertionError("a backward horizon move was not refused")
        except psycopg.Error as exc:
            assert exc.sqlstate == "SBSEC"


# --- operator authority (platform, no tenant) through the dedicated restricted LOGINs ----------


OP, OPS = "bam_op_t", "bam_ops_t"


@pytest.fixture
def op(w: World):  # type: ignore[no-untyped-def]
    from sbam_api.tenancy.provisioning import install_operator_authority, install_platform_interface

    engine = create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    for role in ("bam_platform_owner", OP, OPS, "bam_pj_t"):
        with psycopg.connect(DSN or "", autocommit=True) as root:
            assert not root.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone()
    try:
        with engine.begin() as conn:
            install_platform_interface(conn, job_login="bam_pj_t", password="j")
            install_operator_authority(
                conn, operator_login=OP, password="o", session_login=OPS, session_password="s"
            )
        yield w
    finally:
        engine.dispose()
        with psycopg.connect(w.db, autocommit=True) as c:
            for role in ("bam_platform_owner", OP, OPS, "bam_pj_t"):
                c.execute(f'DROP OWNED BY "{role}" CASCADE')
        with psycopg.connect(DSN or "", autocommit=True) as root:
            for role in ("bam_platform_owner", OP, OPS, "bam_pj_t"):
                root.execute(f'DROP ROLE IF EXISTS "{role}"')


def as_login(w: World, login: str) -> Any:
    base: dict[str, Any] = dict(psycopg.conninfo.conninfo_to_dict(w.db))
    base.update(user=login)
    return psycopg.connect(autocommit=True, **base)


OADMIT = "SELECT * FROM bam_platform.operator_admit_v1(%s,%s,%s,%s::timestamptz,%s,%s,%s)"


def test_ca_op01_operator_sessions_need_a_grant_and_are_enforced(op: World) -> None:
    root_issuer = "https://kc.example/realms/other"
    with as_login(op, OP) as c:
        c.execute(
            "SELECT bam_platform.operator_register_issuer_v1(%s,'policy','tester')", (root_issuer,)
        )
        p1 = c.execute(
            "SELECT bam_platform.operator_grant_v1(%s,'op-sub-1','tester')", (root_issuer,)
        ).fetchone()
        assert p1 is not None
    now = datetime.now(UTC) - timedelta(seconds=5)
    with as_login(op, OPS) as s:
        # a realm role alone is not enough: an unknown subject has no grant
        assert s.execute(
            OADMIT, (root_issuer, "stranger", "sid-x", now, 300, 14400, True)
        ).fetchone()[:2] == ("DENY", "no_current_grant")
        assert (
            s.execute(OADMIT, (root_issuer, "op-sub-1", "sid-1", now, 300, 14400, True)).fetchone()[
                0
            ]
            == "ALLOW"
        )
        assert (
            s.execute(
                OADMIT, (root_issuer, "op-sub-1", "sid-1", now, 300, 14400, False)
            ).fetchone()[0]
            == "ALLOW"
        )
        assert s.execute(
            "SELECT bam_platform.operator_revoke_session_v1(%s,%s)", (root_issuer, "sid-1")
        ).fetchone() == (True,)
        assert s.execute(
            OADMIT, (root_issuer, "op-sub-1", "sid-1", now, 300, 14400, True)
        ).fetchone()[:2] == ("DENY", "admission_revoked")
        with pytest.raises(
            psycopg.errors.InsufficientPrivilege
        ):  # the session login cannot grant or reset
            s.execute("SELECT bam_platform.operator_grant_v1(%s,'x','y')", (root_issuer,))
    with w_root(op) as r:
        r.execute(
            "UPDATE sbam.operator_sessions SET last_interactive_at=now()-interval '10 minutes',initial_auth_at=now()-interval '11 minutes',created_at=now()-interval '11 minutes'"
        )


def w_root(w: World) -> Any:
    return psycopg.connect(w.db, autocommit=True)


def test_ca_op02_cross_principal_disable_and_reset_kill_every_session_with_a_two_person_rule(
    op: World,
) -> None:
    # a customer session of tenant A exists
    assert op.admit("a_cmd", SUB_A, UA, "cust-1")[0] == "ALLOW"
    with as_login(op, OP) as c:
        target = c.execute(
            "SELECT bam_platform.operator_principal_v1(%s,%s)", (ISSUER, SUB_A)
        ).fetchone()[0]
        assert target is not None
        op1 = c.execute(
            "SELECT bam_platform.operator_grant_v1(%s,'root-1','tester')", (ISSUER,)
        ).fetchone()[0]
        op2 = c.execute(
            "SELECT bam_platform.operator_grant_v1(%s,'root-2','tester')", (ISSUER,)
        ).fetchone()[0]
        # a non-operator actor is refused; so is an operator resetting THEMSELVES
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            c.execute(
                "SELECT bam_platform.operator_reset_credentials_v1(%s,%s,'PASSWORD','k0','r')",
                (op1, target),
            )
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            c.execute(
                "SELECT bam_platform.operator_reset_credentials_v1(%s,%s,'MFA','k1','r')",
                (op1, op1),
            )
        assert c.execute(
            "SELECT bam_platform.operator_reset_credentials_v1(%s,%s,'BOTH','k2','lost phone')",
            (target, op1),
        ).fetchone() == (2,)
        assert c.execute(
            "SELECT bam_platform.operator_reset_credentials_v1(%s,%s,'BOTH','k2','lost phone')",
            (target, op1),
        ).fetchone() == (
            2,
        )  # idempotent
        assert c.execute(
            "SELECT bam_platform.operator_reset_credentials_v1(%s,%s,'MFA','k3','break-glass')",
            (op1, op2),
        ).fetchone() == (
            2,
        )  # a DIFFERENT operator may
    assert (
        op.admit("a_cmd", SUB_A, UA, "cust-1")[0] == "DENY"
    )  # the target's session in tenant A is dead
    # a credential reset advanced the horizon, so only a FRESH authentication can sign in again
    time.sleep(1.1)
    assert op.admit("a_cmd", SUB_A, UA, "cust-2", auth_age=0) == ("ALLOW", None)
    with as_login(op, OP) as c:
        # epoch: 1 (register) -> 2 (reset BOTH) -> 3 (disable). One advance per
        # contract (auth-command-boundary.md: revoke/MFA-reset/disable each advance
        # once). Re-sign-in binds the new family to the current epoch; it does not
        # advance. A single advance already invalidates every prior-epoch session,
        # and account_state=DISABLED independently blocks new admits (cust-3 below).
        assert c.execute(
            "SELECT bam_platform.operator_disable_principal_v1(%s,%s,'d1','offboarded')",
            (target, op2),
        ).fetchone() == (3,)
    assert op.admit("a_cmd", SUB_A, UA, "cust-2")[0] == "DENY"
    assert (
        op.admit("a_cmd", SUB_A, UA, "cust-3")[0] == "DENY"
    )  # a disabled account cannot sign in at all
    with w_root(op) as r:
        ops = r.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action IN ('CREDENTIAL_RESET_AUTHORIZED','PRINCIPAL_DISABLED')"
        ).fetchone()
        assert ops == (3,)


def test_ca_op03_no_tenant_login_can_reach_an_operator_routine(op: World) -> None:
    for who in ("a_cmd", "a_read"):
        with op.as_(who, autocommit=True) as c:
            for sql in (
                "SELECT bam_platform.operator_principal_v1('x','y')",
                "SELECT bam_platform.operator_grant_v1('x','y','z')",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    c.execute(sql)
