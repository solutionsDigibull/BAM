"""LOCK: ordered real PostgreSQL locks, not a Python-barrier deadlock (#1394)."""

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Event, current_thread
from typing import Any
from uuid import uuid4

import pytest
from invitation_execution import NOW, World
from sbam_api.identity.models import Tenant, User
from sbam_api.identity.provisioning_models import ProvisioningOperation
from sbam_api.identity.repository import UserRepository
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from .test_1375_identity_schema_db import _stack_up as _stack_up
from .test_1375_identity_schema_db import database as database

pytestmark = pytest.mark.integration


def _tenant_wait_hook(
    prefix: str,
    arrived: Event,
    pids: list[int],
    *,
    enabled: Event | None = None,
    requested: Event | None = None,
) -> Callable[..., None]:
    def before_sql(_connection: Any, cursor: Any, statement: str, *_args: Any) -> None:
        if (
            current_thread().name.startswith(prefix)
            and (enabled is None or enabled.is_set())
            and "FROM sbam.tenants" in statement
            and "FOR UPDATE" in statement
        ):
            cursor.execute("SET LOCAL lock_timeout = '4s'")
            pids.append(cursor.connection.info.backend_pid)
            arrived.set()
            if requested is not None:
                # Both SQL requests must reach PostgreSQL; never wait for caller completion.
                assert requested.wait(5), "caller did not request operation"

    return before_sql


def _wait_for_lock(session: Session, pid: int) -> None:
    limit = time.monotonic() + 3
    while time.monotonic() < limit:
        if (
            session.scalar(
                text("SELECT wait_event_type FROM pg_stat_activity WHERE pid=:pid"), {"pid": pid}
            )
            == "Lock"
        ):
            return
        session.execute(text("SELECT pg_stat_clear_snapshot()"))
        time.sleep(0.01)
    raise AssertionError("worker did not reach PostgreSQL lock wait")


@pytest.mark.parametrize("outcome", ["active", "expired", "replaced"])
def test_lock_t01_t02_tenant_first_caller_and_post_provider_publication(
    database: Engine, tmp_path: Path, outcome: str
) -> None:
    world = World(tmp_path / "unused.sqlite", engine=database)
    assert world.run() == "PREPARED"
    provider_entered, tenant_locked, worker_arrived, caller_requested = (Event() for _ in range(4))
    worker_pid: list[int] = []

    def after_provider() -> None:
        provider_entered.set()
        assert tenant_locked.wait(5), "caller did not acquire tenant"

    world.after = after_provider

    before_sql = _tenant_wait_hook(
        "lock-worker",
        worker_arrived,
        worker_pid,
        enabled=provider_entered,
        requested=caller_requested,
    )

    def caller() -> None:
        assert provider_entered.wait(5)
        with Session(database) as session:
            session.execute(text("SET LOCAL lock_timeout = '4s'"))
            assert session.get(Tenant, world.ctx.tenant_id, with_for_update=True) is not None
            tenant_locked.set()
            assert worker_arrived.wait(5)
            caller_requested.set()
            row = session.get(ProvisioningOperation, world.operation, with_for_update=True)
            assert row is not None
            # Prove the worker actually waits on a database lock before the caller releases it.
            _wait_for_lock(session, worker_pid[0])
            if outcome == "expired":
                world.now = NOW + timedelta(minutes=3)
            elif outcome == "replaced":
                row.lease_owner = uuid4()
                row.lease_fence += 1
                row.lease_until = NOW + timedelta(minutes=4)
            session.commit()

    event.listen(database, "before_cursor_execute", before_sql)
    try:
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="lock-caller") as callers:
            future = callers.submit(caller)
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="lock-worker") as workers:
                result = workers.submit(world.run)
                try:
                    errors: list[Exception] = []
                    values: list[Any] = []
                    for pending in (future, result):
                        try:
                            values.append(pending.result(timeout=12))
                        except Exception as error:
                            errors.append(error)
                    if errors:
                        database_errors = [
                            error for error in errors if isinstance(error, DBAPIError)
                        ]
                        if database_errors:
                            code = getattr(database_errors[0].orig, "sqlstate", None)
                            assert code in {"40P01", "55P03"}, "unrelated PostgreSQL failure"
                            raise AssertionError(
                                f"inverse lock order: PostgreSQL SQLSTATE {code}"
                            ) from database_errors[0]
                        raise errors[0]
                    actual = values[1]
                finally:
                    caller_requested.set()
                    tenant_locked.set()
            assert actual == ("ACTIVE" if outcome == "active" else "LOST_LEASE")
        row = world.row()
        assert row.state == ("ACTIVE" if outcome == "active" else "PREPARED")
        with world.sessions() as session:
            mirror = UserRepository(session, world.ctx).get(world.subject)
            assert mirror is not None
            assert mirror.status == ("ACTIVE" if outcome == "active" else "INVITED")
        assert world.checked_out == 0
    finally:
        event.remove(database, "before_cursor_execute", before_sql)
        event.remove(database, "checkout", world.checkout)
        event.remove(database, "checkin", world.checkin)


def test_lock_t03_integrity_retry_reacquires_tenant_after_rollback(
    database: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sbam_api.identity import invitation_provisioning as executor
    from sbam_api.identity.provisioning_repository import ProvisioningRepository

    world = World(tmp_path / "unused.sqlite", engine=database)
    original_retry = ProvisioningRepository.retry

    def collision(*args: Any, **kwargs: Any) -> None:
        raise IntegrityError("synthetic mirror conflict", {}, Exception())

    def retry(repo: ProvisioningRepository, *args: Any, **kwargs: Any) -> bool:
        # A fresh independent owner must fail NOWAIT: rollback must not leave retry without
        # the common tenant authority lock. No listener ordering or sleep proves this check.
        with Session(database) as other:
            try:
                other.execute(text("SET LOCAL lock_timeout = '1s'"))
                other.get(Tenant, world.ctx.tenant_id, with_for_update={"nowait": True})
            except DBAPIError as error:
                assert getattr(error.orig, "sqlstate", None) == "55P03"
            else:
                raise AssertionError("retry lost tenant authority lock after rollback")
        return original_retry(repo, *args, **kwargs)

    monkeypatch.setattr(executor, "_mirror", collision)
    monkeypatch.setattr(ProvisioningRepository, "retry", retry)
    try:
        assert world.run() == "RETRY"
        row = world.row()
        assert row.state == row.checkpoint == "PENDING"
        assert row.last_error_code == "IDP_CONFLICT"
        assert world.checked_out == 0
    finally:
        event.remove(database, "checkout", world.checkout)
        event.remove(database, "checkin", world.checkin)


@pytest.mark.parametrize("change", ["revoked", "prepared_deactivated"])
def test_lock_t04_t05_preclaim_source_and_state_follow_blocking_tenant_lock(
    database: Engine,
    tmp_path: Path,
    change: str,
) -> None:
    from sbam_api.invitations.models import Invitation

    world = World(tmp_path / "unused.sqlite", engine=database)
    arrived = Event()
    worker_pid: list[int] = []

    before_sql = _tenant_wait_hook("preclaim-worker", arrived, worker_pid)

    event.listen(database, "before_cursor_execute", before_sql)
    try:
        with Session(database) as caller:
            assert caller.get(Tenant, world.ctx.tenant_id, with_for_update=True) is not None
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="preclaim-worker") as pool:
                future = pool.submit(world.run)
                try:
                    assert arrived.wait(5)
                    _wait_for_lock(caller, worker_pid[0])
                    if change == "revoked":
                        invitation = caller.get(Invitation, world.invitation)
                        assert invitation is not None
                        invitation.state = "REVOKED"
                    else:
                        operation = caller.get(ProvisioningOperation, world.operation)
                        assert operation is not None
                        operation.state = operation.checkpoint = "PREPARED"
                        operation.idp_subject = str(world.subject)
                        UserRepository(caller, world.ctx).add(
                            User(
                                id=world.subject,
                                keycloak_sub=str(world.subject),
                                email="recipient@example.test",
                                portal_roles=["sbam-fde"],
                                status="DEACTIVATED",
                            )
                        )
                    caller.commit()
                    assert future.result(timeout=8) == "REFUSED"
                finally:
                    caller.rollback()
        assert world.calls == []
        assert world.row().attempts == 0
        assert world.checked_out == 0
    finally:
        event.remove(database, "before_cursor_execute", before_sql)
        event.remove(database, "checkout", world.checkout)
        event.remove(database, "checkin", world.checkin)
