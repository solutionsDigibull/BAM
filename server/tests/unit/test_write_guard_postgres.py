"""M5: real two-connection proof of the ordered authority guard (revoke-first, business-first,
grant changes, tenant/project order, late expiry, savepoints, replay)."""

import threading
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from sbam_api.core.conventions import ApiError
from sbam_api.db.session import make_engine
from sbam_api.db.write_guard import WriteAuthority, acquire, install, recheck_before_commit
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import PA, UA, A, migrate

pytest_plugins = ("test_project_tenant_root_postgres",)
UB2 = uuid.uuid4()
ISSUER, SID = "https://kc.example/realms/sbam", "sid-g"
NOW = datetime.now(UTC)


class Clock:
    def __init__(self) -> None:
        self.offset = timedelta(0)

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.offset


@pytest.fixture
def pg(db: str) -> Iterator[tuple[str, sessionmaker[Session], Clock]]:
    migrate(db, "upgrade", "head")
    with psycopg.connect(db) as conn:
        conn.execute("UPDATE sbam.users SET portal_roles='{sbam-admin}' WHERE id=%s", (UA,))
        conn.execute(
            "INSERT INTO sbam.user_sessions(id,tenant_id,issuer,subject,keycloak_sid,role,"
            "authenticated_at,last_activity_at,idle_seconds,absolute_seconds,row_version,client_id)"
            "VALUES(%s,%s,%s,%s,%s,'sbam-admin',now(),now(),600,28800,1,'sbam-admin')",
            (uuid.uuid4(), A, ISSUER, str(UA), SID),
        )
    engine = make_engine(db, poolclass=NullPool)
    try:
        yield db, sessionmaker(engine, expire_on_commit=False), Clock()
    finally:
        engine.dispose()


def authority(clock: Clock, **kw: object) -> WriteAuthority:
    return WriteAuthority(A, UA, frozenset({"sbam-admin"}), SID, ISSUER, clock=clock, **kw)  # type: ignore[arg-type]


def _wait_blocked(thread: threading.Thread) -> None:
    time.sleep(0.6)
    assert thread.is_alive()


def test_guard_pg01_revoke_first_blocks_the_write_until_commit_then_denies_it(pg) -> None:  # type: ignore[no-untyped-def]
    dsn, sessions, clock = pg
    revoker = psycopg.connect(dsn)  # a revoke in flight holds the lease row lock
    revoker.execute("UPDATE sbam.user_sessions SET revoked_at=now() WHERE keycloak_sid=%s", (SID,))
    out: dict[str, object] = {}

    def write() -> None:
        with sessions() as session:
            try:
                acquire(session, authority(clock))
                out["r"] = "allowed"
            except ApiError as error:
                out["r"] = error.status

    thread = threading.Thread(target=write)
    thread.start()
    _wait_blocked(thread)
    revoker.commit()
    thread.join(5)
    assert out["r"] == 401
    revoker.close()


def test_guard_pg02_business_first_holds_authority_until_commit_and_revoke_waits(pg) -> None:  # type: ignore[no-untyped-def]
    dsn, sessions, clock = pg
    writer = sessions()
    acquire(writer, authority(clock))  # the business transaction owns the authority guards
    done = threading.Event()

    def revoke() -> None:
        with psycopg.connect(dsn) as conn:
            conn.execute(
                "UPDATE sbam.user_sessions SET revoked_at=now() WHERE keycloak_sid=%s", (SID,)
            )
        done.set()

    thread = threading.Thread(target=revoke)
    thread.start()
    time.sleep(0.6)
    assert not done.is_set()  # the revoke is linearized AFTER the in-flight write
    writer.execute(text("UPDATE sbam.projects SET name='kept' WHERE id=:p"), {"p": PA})
    writer.commit()
    thread.join(5)
    assert done.is_set()
    with sessions() as session, pytest.raises(ApiError):
        acquire(session, authority(clock))  # business after the revoke: denied
    writer.close()


@pytest.mark.parametrize("change", ["role", "deactivate", "membership", "tenant"])
def test_guard_pg03_concurrent_grant_changes_are_linearized_and_then_enforced(pg, change) -> None:  # type: ignore[no-untyped-def]
    dsn, sessions, clock = pg
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO sbam.project_members(id,tenant_id,project_id,user_id,role,row_version)"
            "VALUES(%s,%s,%s,%s,'FDE',1)",
            (uuid.uuid4(), A, PA, UA),
        )
        conn.execute("UPDATE sbam.users SET portal_roles='{sbam-fde}' WHERE id=%s", (UA,))
    fde = WriteAuthority(A, UA, frozenset({"sbam-fde"}), SID, ISSUER, project_id=PA, clock=clock)
    statements = {
        "role": ("UPDATE sbam.users SET portal_roles='{}' WHERE id=%s", UA),
        "deactivate": ("UPDATE sbam.users SET status='DEACTIVATED' WHERE id=%s", UA),
        "membership": ("DELETE FROM sbam.project_members WHERE user_id=%s", UA),
        "tenant": ("UPDATE sbam.tenants SET status='SUSPENDED' WHERE id=%s", A),
    }
    sql, arg = statements[change]
    holder = sessions()
    acquire(holder, fde)
    done = threading.Event()

    def mutate() -> None:
        with psycopg.connect(dsn) as conn:
            conn.execute(sql, (arg,))
        done.set()

    thread = threading.Thread(target=mutate)
    thread.start()
    time.sleep(0.6)
    assert not done.is_set()
    holder.commit()
    thread.join(5)
    with sessions() as session, pytest.raises(ApiError) as caught:
        acquire(
            session,
            WriteAuthority(A, UA, frozenset({"sbam-fde"}), SID, ISSUER, project_id=PA, clock=clock),
        )
    assert caught.value.status in {401, 403}
    holder.close()


def test_guard_pg04_tenant_then_project_order_has_no_inversion_deadlock(pg) -> None:  # type: ignore[no-untyped-def]
    _, sessions, clock = pg
    errors: list[str] = []

    def run(project_first_writer: bool) -> None:
        for _ in range(15):
            try:
                with sessions() as session:
                    acquire(
                        session,
                        authority(
                            clock,
                            project_id=PA,
                            exclusive=frozenset({"project" if project_first_writer else "tenant"}),
                        ),
                    )
                    if project_first_writer:  # a writer that updates the project row itself
                        session.execute(
                            text("UPDATE sbam.projects SET name=name WHERE id=:p"), {"p": PA}
                        )
                    else:  # a writer that updates the tenant row itself, in the SAME order
                        session.execute(
                            text("UPDATE sbam.tenants SET updated_at=now() WHERE id=:t"), {"t": A}
                        )
                    session.commit()
            except Exception as exc:
                errors.append(str(exc)[:160])
                return

    threads = [threading.Thread(target=run, args=(i % 2 == 0,)) for i in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert errors == []


def test_guard_pg05_late_expiry_refuses_the_commit_and_nothing_persists(pg) -> None:  # type: ignore[no-untyped-def]
    dsn, sessions, clock = pg
    session = sessions()
    install(session, lambda: authority(clock), lambda: True)
    session.execute(text("UPDATE sbam.projects SET name='late' WHERE id=:p"), {"p": PA})
    clock.offset = timedelta(minutes=11)  # the admin idle limit passes while locks are held
    with pytest.raises(ApiError) as caught:
        session.commit()
    assert caught.value.status == 401
    session.rollback()
    session.close()
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT name FROM sbam.projects WHERE id=%s", (PA,)).fetchone() != (
            "late",
        )


def test_guard_pg06_savepoint_rollback_keeps_the_outer_guards_held(pg) -> None:  # type: ignore[no-untyped-def]
    dsn, sessions, clock = pg
    session = sessions()
    install(session, lambda: authority(clock), lambda: True)
    session.execute(text("UPDATE sbam.projects SET name='outer' WHERE id=:p"), {"p": PA})
    nested = session.begin_nested()
    session.execute(text("UPDATE sbam.projects SET name='inner' WHERE id=:p"), {"p": PA})
    nested.rollback()
    blocked = threading.Event()

    def revoke() -> None:
        with psycopg.connect(dsn) as conn:
            conn.execute(
                "UPDATE sbam.user_sessions SET revoked_at=now() WHERE keycloak_sid=%s", (SID,)
            )
        blocked.set()

    thread = threading.Thread(target=revoke)
    thread.start()
    time.sleep(0.6)
    assert not blocked.is_set()  # R0 is still held after the savepoint rolled back
    session.commit()
    thread.join(5)
    assert blocked.is_set()
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT name FROM sbam.projects WHERE id=%s", (PA,)).fetchone() == (
            "outer",
        )
    session.close()


def test_guard_pg07_armed_session_without_authority_cannot_write_and_unarmed_can(pg) -> None:  # type: ignore[no-untyped-def]
    dsn, sessions, _ = pg
    unarmed = sessions()
    install(unarmed, lambda: None, lambda: False)
    unarmed.execute(text("UPDATE sbam.projects SET name='auth-phase' WHERE id=:p"), {"p": PA})
    unarmed.commit()
    armed = sessions()
    install(armed, lambda: None, lambda: True)
    with pytest.raises(ApiError) as caught:
        armed.execute(text("UPDATE sbam.projects SET name='bypass' WHERE id=:p"), {"p": PA})
    assert caught.value.status == 403
    armed.rollback()
    recheck_before_commit(armed)  # no authority: nothing to recheck, never raises
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT name FROM sbam.projects WHERE id=%s", (PA,)).fetchone() == (
            "auth-phase",
        )


def test_guard_pg08_unknown_commit_replay_is_idempotent_by_key(pg) -> None:  # type: ignore[no-untyped-def]
    """A retry after an unconfirmed commit must not duplicate the effect: the unique key decides."""
    dsn, sessions, clock = pg
    with psycopg.connect(dsn) as conn:
        conn.execute("CREATE TABLE sbam.replay_probe(k text PRIMARY KEY, n int)")
    for _ in range(2):  # first attempt "commits but the ack is lost"; the retry replays it
        session = sessions()
        install(session, lambda: authority(clock), lambda: True)
        session.execute(
            text("INSERT INTO sbam.replay_probe VALUES('idem-1',1) ON CONFLICT (k) DO NOTHING")
        )
        session.commit()
        session.close()
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT count(*) FROM sbam.replay_probe").fetchone() == (1,)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE sbam.projects SET name='x'",
        "/* harmless comment */ UPDATE sbam.projects SET name='x'",
        "-- note\nUPDATE sbam.projects SET name='x'",
        "/* a */ /* b */\n  (INSERT INTO sbam.projects(id) VALUES (gen_random_uuid()))",
        "WITH x AS (DELETE FROM sbam.project_members RETURNING 1) SELECT * FROM x",
        "-- c\nTRUNCATE sbam.project_members",
    ],
)
def test_guard_pg09_every_dml_spelling_including_comment_led_is_detected(statement: str) -> None:
    from sbam_api.db.write_guard import is_dml

    assert is_dml(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 1 FROM sbam.users FOR UPDATE",
        "/* UPDATE */ SELECT 'DELETE FROM x'",
        "-- UPDATE sbam.projects\nSELECT 1",
    ],
)
def test_guard_pg10_reads_and_comment_text_are_not_writes(statement: str) -> None:
    from sbam_api.db.write_guard import is_dml

    assert not is_dml(statement)


def test_guard_pg11_comment_led_write_on_an_armed_session_is_refused(pg) -> None:  # type: ignore[no-untyped-def]
    _, sessions, _ = pg
    armed = sessions()
    install(armed, lambda: None, lambda: True)
    with pytest.raises(ApiError):
        armed.execute(
            text("/* sneaky */ UPDATE sbam.projects SET name='bypass' WHERE id=:p"), {"p": PA}
        )
    armed.close()


def test_guard_pg12_installed_hook_composes_with_acquire_without_recursion(pg) -> None:  # type: ignore[no-untyped-def]
    """A write that DECLARES tenant intent through the installed hook (acquire issues its own
    FOR NO KEY UPDATE on tenants) completes, takes the declared mode and holds it to commit."""
    dsn, sessions, clock = pg
    session = sessions()
    install(session, lambda: authority(clock), lambda: True)
    session.execute(text("UPDATE sbam.tenants SET updated_at=now() WHERE id=:t"), {"t": A})
    blocked = threading.Event()

    def competitor() -> None:
        with psycopg.connect(dsn) as conn:
            conn.execute("UPDATE sbam.tenants SET name=name WHERE id=%s", (A,))
        blocked.set()

    thread = threading.Thread(target=competitor)
    thread.start()
    time.sleep(0.6)
    assert not blocked.is_set()  # the tenant row is held exclusively, in protocol order
    session.commit()
    thread.join(5)
    assert blocked.is_set()
    session.close()


def test_guard_pg13_mutual_actors_editing_each_other_do_not_deadlock(pg) -> None:  # type: ignore[no-untyped-def]
    dsn, sessions, clock = pg
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "UPDATE sbam.users SET portal_roles='{sbam-admin}',status='ACTIVE' WHERE id=%s", (UA,)
        )
        conn.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version)"
            "VALUES(%s,%s,%s,'{sbam-admin}','ACTIVE',1)",
            (UB2, A, str(UB2)),
        )
        for who, sid in ((UA, "ma"), (UB2, "mb")):
            conn.execute(
                "INSERT INTO sbam.user_sessions(id,tenant_id,issuer,subject,keycloak_sid,role,"
                "authenticated_at,last_activity_at,idle_seconds,absolute_seconds,row_version)"
                "VALUES(%s,%s,%s,%s,%s,'sbam-admin',now(),now(),600,28800,1)",
                (uuid.uuid4(), A, ISSUER, str(who), sid),
            )
    barrier, errors = threading.Barrier(2), []

    def edit(actor: uuid.UUID, target: uuid.UUID, sid: str) -> None:
        try:
            with sessions() as session:
                auth = WriteAuthority(
                    A,
                    actor,
                    frozenset({"sbam-admin"}),
                    sid,
                    ISSUER,
                    clock=clock,
                    other_users=(target,),
                    exclusive=frozenset({"users"}),
                )
                barrier.wait(5)
                acquire(session, auth)
                session.commit()
        except Exception as exc:
            errors.append(str(exc)[:120])

    for _ in range(10):
        barrier.reset()
        threads = [
            threading.Thread(target=edit, args=(UA, UB2, "ma")),
            threading.Thread(target=edit, args=(UB2, UA, "mb")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(15)
    assert errors == []


def test_guard_pg14_archived_project_and_inactive_users_refused_under_lock(pg) -> None:  # type: ignore[no-untyped-def]
    dsn, sessions, clock = pg
    with psycopg.connect(dsn) as conn:
        conn.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (PA,))
    with sessions() as session, pytest.raises(ApiError) as caught:
        acquire(session, authority(clock, project_id=PA))
    assert caught.value.status == 403
    with psycopg.connect(dsn) as conn:
        conn.execute("UPDATE sbam.projects SET status='ACTIVE' WHERE id=%s", (PA,))
        conn.execute("UPDATE sbam.users SET status='INVITED' WHERE id=%s", (UA,))
    with sessions() as session, pytest.raises(ApiError):
        acquire(session, authority(clock))
    with psycopg.connect(dsn) as conn:
        conn.execute("UPDATE sbam.users SET status='ACTIVE', deleted_at=now() WHERE id=%s", (UA,))
    with sessions() as session, pytest.raises(ApiError):
        acquire(session, authority(clock))


def test_guard_pg15_expiry_during_the_lease_lock_wait_is_judged_after_the_wait(pg) -> None:  # type: ignore[no-untyped-def]
    from sqlalchemy import event

    _, sessions, clock = pg
    session = sessions()
    conn = session.connection()

    @event.listens_for(conn, "after_cursor_execute")
    def _slow_lease(c, cur, statement, *rest):  # type: ignore[no-untyped-def]
        if "FROM sbam.user_sessions" in statement:
            clock.offset = timedelta(
                minutes=11
            )  # the wait on the lease row outlasts the idle limit

    with pytest.raises(ApiError) as caught:
        acquire(session, authority(clock))
    assert caught.value.status == 401
    session.rollback()
    session.close()


def test_guard_pg16_expiry_during_the_final_recheck_query_is_judged_after_it(pg) -> None:  # type: ignore[no-untyped-def]
    from sqlalchemy import event

    _, sessions, clock = pg
    session = sessions()
    install(session, lambda: authority(clock), lambda: True)
    session.execute(text("UPDATE sbam.projects SET name='slow' WHERE id=:p"), {"p": PA})
    conn = session.connection()

    @event.listens_for(conn, "after_cursor_execute")
    def _slow_recheck(c, cur, statement, *rest):  # type: ignore[no-untyped-def]
        if statement.lstrip().startswith("SELECT last_activity_at"):
            clock.offset = timedelta(minutes=11)  # the recheck query itself outlasts the limit

    with pytest.raises(ApiError) as caught:
        session.commit()
    assert caught.value.status == 401
    session.rollback()
    session.close()
