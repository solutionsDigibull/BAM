"""Real two-connection PostgreSQL proof of the session-lease lock protocol (M5/M6).

The lease row is the one lock `admit` takes (FOR UPDATE); `revoke_subject` updates the same rows and
the user's horizon in ONE statement order (leases, then user), and `admit` only READS the user.
So revoke-first and admit-first are both linearized by the row lock, and no cycle exists.
"""

import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime

import psycopg
import pytest
from sbam_api.core.conventions import ApiError
from sbam_api.db.session import make_engine
from sbam_api.identity.models import UserSession
from sbam_api.identity.repositories.session_leases import SessionEnforcer
from sbam_api.identity.session_policy import Activity
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import UA, A, migrate

pytest_plugins = ("test_project_tenant_root_postgres",)
ISSUER = "https://kc.example/realms/sbam"


@pytest.fixture
def pg(db: str) -> Iterator[tuple[str, sessionmaker[Session]]]:
    migrate(db, "upgrade", "head")
    engine = make_engine(db, poolclass=NullPool)
    try:
        yield db, sessionmaker(engine, expire_on_commit=False)
    finally:
        engine.dispose()


def _admit(
    sessions: sessionmaker[Session],
    enforcer: SessionEnforcer,
    sid: str,
    activity: Activity = Activity.HUMAN_COMMAND,
) -> None:
    with sessions() as session:
        enforcer.admit(
            session,
            tenant_id=A,
            subject=str(UA),
            sid=sid,
            client_id="sbam-admin",
            roles=frozenset({"sbam-admin"}),
            auth_time=int(datetime.now(UTC).timestamp()),
            issued_at=None,
            activity=activity,
        )


def test_locks_pg01_revoke_first_blocks_admit_until_commit_then_admit_is_denied(
    pg: tuple[str, sessionmaker[Session]],
) -> None:
    dsn, sessions = pg
    enforcer = SessionEnforcer(ISSUER)
    _admit(sessions, enforcer, "s1")
    revoker = sessions()
    enforcer.revoke_subject(revoker, tenant_id=A, subject=str(UA), reason="roles_changed")
    outcome: dict[str, object] = {}

    def late_admit() -> None:
        started = time.monotonic()
        try:
            _admit(sessions, enforcer, "s1")
            outcome["result"] = "allowed"
        except ApiError as error:
            outcome["result"] = error.status
        outcome["waited"] = time.monotonic() - started

    thread = threading.Thread(target=late_admit)
    thread.start()
    time.sleep(0.6)
    assert thread.is_alive()  # the admit is waiting on the revoker's row lock, not admitted
    revoker.commit()
    thread.join(5)
    assert outcome["result"] == 401 and float(outcome["waited"]) >= 0.5  # type: ignore[arg-type]
    with psycopg.connect(dsn) as conn:
        assert conn.execute(
            "SELECT revoked_reason FROM sbam.user_sessions WHERE keycloak_sid='s1'"
        ).fetchone() == ("roles_changed",)
    revoker.close()


def test_locks_pg02_admit_first_completes_before_a_concurrent_revoke_and_later_calls_fail(
    pg: tuple[str, sessionmaker[Session]],
) -> None:
    dsn, sessions = pg
    enforcer = SessionEnforcer(ISSUER)
    _admit(sessions, enforcer, "s2")
    holder = sessions()  # an in-flight admission: holds the lease row lock
    holder.execute(select(UserSession).where(UserSession.keycloak_sid == "s2").with_for_update())
    done = threading.Event()

    def revoke() -> None:
        with sessions() as session:
            enforcer.revoke_subject(session, tenant_id=A, subject=str(UA), reason="deactivated")
            session.commit()
        done.set()

    thread = threading.Thread(target=revoke)
    thread.start()
    time.sleep(0.6)
    assert not done.is_set()  # the revoke waits for the in-flight admission
    holder.commit()  # the admission linearizes BEFORE the revoke
    thread.join(5)
    assert done.is_set()
    with pytest.raises(ApiError):
        _admit(sessions, enforcer, "s2")  # business after the revoke: denied
    with psycopg.connect(dsn) as conn:
        assert conn.execute(
            "SELECT sessions_valid_after IS NOT NULL FROM sbam.users WHERE id=%s", (UA,)
        ).fetchone() == (True,)
    holder.close()


def test_locks_pg03_concurrent_admits_and_revokes_never_deadlock_and_end_revoked(
    pg: tuple[str, sessionmaker[Session]],
) -> None:
    _, sessions = pg
    enforcer = SessionEnforcer(ISSUER)
    for n in range(4):
        _admit(sessions, enforcer, f"c{n}")
    errors: list[str] = []
    stop = threading.Event()

    def admitter(n: int) -> None:
        while not stop.is_set():
            try:
                _admit(sessions, enforcer, f"c{n}")
            except ApiError:
                pass  # revoked/expired is an allowed outcome
            except Exception as exc:
                errors.append(type(exc).__name__ + ":" + str(exc)[:80])
                return

    def revoker() -> None:
        for _ in range(25):
            try:
                with sessions() as session:
                    enforcer.revoke_subject(session, tenant_id=A, subject=str(UA), reason="x")
                    session.commit()
            except Exception as exc:
                errors.append(type(exc).__name__ + ":" + str(exc)[:80])
                return

    threads = [threading.Thread(target=admitter, args=(n,)) for n in range(4)]
    for thread in threads:
        thread.start()
    revoker()
    stop.set()
    for thread in threads:
        thread.join(5)
    assert errors == []
    for n in range(4):
        with pytest.raises(ApiError):
            _admit(sessions, enforcer, f"c{n}")
    with sessions() as session:
        assert (
            session.execute(
                text("SELECT count(*) FROM sbam.user_sessions WHERE revoked_at IS NULL")
            ).scalar_one()
            == 0
        )
