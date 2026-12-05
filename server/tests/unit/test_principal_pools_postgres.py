# ruff: noqa: F811
"""Actual restricted-LOGIN proof of the principal-keyed pool manager (M3)."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
import sqlalchemy.exc
from psycopg import sql
from sbam_api.tenancy.connection_budget import PrincipalConnectionBudget
from sbam_api.tenancy.principal_lifecycle import PgBackendTerminator
from sbam_api.tenancy.principal_pools import PoolConfig, PrincipalPoolManager, StaticDirectory
from sbam_api.tenancy.principal_registry import register_principal, retire_principal
from sbam_api.tenancy.principal_sessions import (
    PrincipalBinding,
    PrincipalCapability,
    PrincipalPurpose,
    PrincipalUnavailableError,
)
from sqlalchemy import URL, text
from sqlalchemy.engine import make_url
from test_fixed_login_security_postgres import A, B, World, world  # noqa: F401

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning")


class Rig:
    """Manager wired to the owned fixture: real LOGINs over the owned socket (trust auth)."""

    def __init__(self, world: World, *, limit: int = 8, **config: Any) -> None:
        self.world = world
        self.bindings: set[PrincipalBinding] = {world.a, world.b, world.command, world.retire}
        self.issued: list[str] = []
        self.budget = PrincipalConnectionBudget(limit=limit, per_tenant_limit=limit)
        self.manager = PrincipalPoolManager(
            directory=StaticDirectory(lambda: frozenset(self.bindings)),
            issue=self.issue,
            shared_budget=self.budget,
            config=PoolConfig(**config),
            connect=self.connect,
            terminator=PgBackendTerminator(self._maintenance),
        )

    @property
    def _maintenance(self) -> str:
        return make_url(self.world.url).render_as_string(hide_password=False)

    def issue(self, binding: PrincipalBinding) -> PrincipalCapability:
        self.issued.append(binding.login)
        now = datetime.now(UTC)
        url = URL.create(
            "postgresql+psycopg",
            binding.login,
            "synthetic-secret",
            "db.invalid",
            5432,
            binding.database,
            {"sslmode": "verify-full"},
        )
        return PrincipalCapability(
            binding, url, now - timedelta(seconds=1), now + timedelta(seconds=30)
        )

    def connect(self, capability: PrincipalCapability) -> psycopg.Connection[tuple[object, ...]]:
        # The owned fixture is a trust-auth Unix socket; the LOGIN name is still the capability's.
        return psycopg.connect(
            make_url(self.world.url)
            .set(username=capability.binding.login)
            .render_as_string(hide_password=False)
        )

    def backends(self, login: str) -> int:
        with psycopg.connect(self._maintenance) as conn:
            return int(
                conn.execute(
                    "SELECT count(*) FROM pg_stat_activity WHERE usename=%s", (login,)
                ).fetchone()[
                    0
                ]  # type: ignore[index]
            )


@pytest.fixture
def rig(world: World) -> Iterator[Rig]:
    instance = Rig(world)
    try:
        yield instance
    finally:
        instance.manager.close()


def _rows(session: object) -> list[str]:
    return [r[0] for r in session.execute(text("SELECT payload FROM public.fixed_rows")).all()]  # type: ignore[attr-defined]


def test_pool_pg01_each_tenant_sees_only_its_own_rows_through_its_own_login(rig: Rig) -> None:
    with rig.manager.session(A, PrincipalPurpose.READ) as session:
        assert _rows(session) == ["A"]
        assert session.execute(text("SELECT session_user")).scalar_one() == rig.world.a.login
    with rig.manager.session(B, PrincipalPurpose.READ) as session:
        assert _rows(session) == ["B"]
        assert session.execute(text("SELECT session_user")).scalar_one() == rig.world.b.login


def test_pool_pg02_missing_wrong_purpose_and_null_scope_fail_closed(rig: Rig) -> None:
    for tenant, purpose in (
        (A, PrincipalPurpose.PRIVATE),  # no private binding
        (uuid.uuid4(), PrincipalPurpose.READ),  # unknown tenant
    ):
        with pytest.raises(PrincipalUnavailableError):
            rig.manager.checkout(tenant, purpose)
    with pytest.raises(PrincipalUnavailableError):
        rig.manager.checkout(None, PrincipalPurpose.READ)  # type: ignore[arg-type]
    with pytest.raises(PrincipalUnavailableError):
        rig.manager.checkout(uuid.UUID(int=0), PrincipalPurpose.READ)
    assert rig.manager.stats()["sockets"] == 0  # nothing dialled for refused requests


def test_pool_pg03_pool_reuse_keeps_one_socket_and_does_not_leak_session_state(rig: Rig) -> None:
    for _ in range(5):
        with rig.manager.session(A, PrincipalPurpose.READ) as session:
            assert session.execute(
                text("SELECT current_setting('app.leak', true)")
            ).scalar_one() in (None, "")
            session.execute(text("SELECT set_config('app.leak', :t, false)"), {"t": str(B)})
            session.commit()
    assert rig.manager.stats()["sockets"] == 1
    assert len(rig.issued) == 1  # one credential issuance for the one physical connection
    assert rig.backends(rig.world.a.login) == 1


def test_pool_pg04_shared_budget_bounds_sockets_and_reclaims_idle_pools(
    world: World,
) -> None:
    rig = Rig(world, limit=1)
    try:
        held = rig.manager.checkout(A, PrincipalPurpose.READ)
        assert _rows(held) == ["A"]  # socket held (open transaction)
        with pytest.raises(PrincipalUnavailableError):
            with rig.manager.session(B, PrincipalPurpose.READ) as other:
                _rows(other)
        assert rig.backends(world.b.login) == 0
        held.close()  # idle now: its pool can be reclaimed for another principal
        with rig.manager.session(B, PrincipalPurpose.READ) as other:
            assert _rows(other) == ["B"]
        assert rig.backends(world.a.login) == 0
        assert rig.budget.snapshot().active == 1
    finally:
        rig.manager.close()


def test_pool_pg05_idle_eviction_frees_budget(world: World) -> None:
    rig = Rig(world, limit=2, idle_seconds=0.001)
    try:
        with rig.manager.session(A, PrincipalPurpose.READ) as session:
            _rows(session)
        assert rig.budget.snapshot().active == 1
        import time

        time.sleep(0.01)
        assert rig.manager.evict_idle() == 1
        assert rig.budget.snapshot().active == 0
        assert rig.backends(world.a.login) == 0
    finally:
        rig.manager.close()


def test_pool_pg06_retired_registry_binding_stops_warm_socket_at_next_transaction(rig: Rig) -> None:
    world = rig.world
    with rig.manager.session(A, PrincipalPurpose.JOB) as session:
        assert _rows(session) == ["A"]
    with world.engine.begin() as conn:
        retire_principal(conn, role_oid=world.oids[world.retire.login], operation_id=uuid.uuid4())
    with pytest.raises(PrincipalUnavailableError):
        with rig.manager.session(A, PrincipalPurpose.JOB) as session:
            _rows(session)
    assert rig.backends(world.retire.login) == 1  # warm socket exists until rotation closes it
    rig.manager.retire(world.retire)  # idle socket closed by the pool; the adapter finds none left
    assert rig.backends(world.retire.login) == 0


def test_pool_pg07_rotation_evicts_old_generation_and_terminates_old_backends(rig: Rig) -> None:
    world = rig.world
    new_login = "rot_" + uuid.uuid4().hex[:10]
    with psycopg.connect(rig._maintenance, autocommit=True) as root:
        root.execute(
            sql.SQL("CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS").format(
                sql.Identifier(new_login)
            )
        )
        oid = root.execute("SELECT oid FROM pg_roles WHERE rolname=%s", (new_login,)).fetchone()[0]  # type: ignore[index]
    new = PrincipalBinding(A, new_login, world.a.database, 2, PrincipalPurpose.READ)
    try:
        with world.engine.begin() as conn:
            register_principal(
                conn, new, role_oid=oid, valid_until=world.until, operation_id=uuid.uuid4()
            )
            conn.exec_driver_sql(
                sql.SQL("GRANT SELECT ON public.fixed_rows TO {}")
                .format(sql.Identifier(new_login))
                .as_string()
            )
        old_session = rig.manager.checkout(A, PrincipalPurpose.READ)
        assert _rows(old_session) == ["A"]  # old generation 1 socket, open transaction
        rig.bindings.add(new)  # directory now exposes generation 2 as the newest
        with rig.manager.session(A, PrincipalPurpose.READ) as session:
            assert session.execute(text("SELECT session_user")).scalar_one() == new_login
            assert (
                session.execute(
                    text("SELECT credential_generation FROM bam_guard.tenant_binding()")
                ).scalar_one()
                == 2
            )
        # The superseded pool is fenced: the checked-out old session's backend was terminated.
        assert rig.backends(world.a.login) == 0
        with pytest.raises(sqlalchemy.exc.DBAPIError):
            _rows(old_session)
        assert rig.manager.stats()["retired_pools"] == 1  # still on the books while checked out
        old_session.close()
        assert rig.manager.stats()["retired_pools"] == 0  # gone only after its socket closed
    finally:
        rig.manager.close()
        with psycopg.connect(rig._maintenance, autocommit=True) as root:
            root.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename=%s",
                (new_login,),
            )
        with world.engine.begin() as conn:
            conn.exec_driver_sql(
                sql.SQL("REVOKE ALL ON public.fixed_rows FROM {}")
                .format(sql.Identifier(new_login))
                .as_string()
            )
            conn.exec_driver_sql(
                sql.SQL("REVOKE USAGE ON SCHEMA bam_guard FROM {}")
                .format(sql.Identifier(new_login))
                .as_string()
            )
            conn.exec_driver_sql(
                sql.SQL("REVOKE EXECUTE ON FUNCTION bam_guard.tenant_binding() FROM {}")
                .format(sql.Identifier(new_login))
                .as_string()
            )
        with psycopg.connect(rig._maintenance, autocommit=True) as root:
            root.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(new_login)))


def test_pool_pg08_failed_physical_close_keeps_admission_counted_and_never_reports_free(
    world: World,
) -> None:
    rig = Rig(world, limit=2)
    real_connect = rig.connect
    sockets: list[psycopg.Connection[tuple[object, ...]]] = []

    def failing(capability: PrincipalCapability) -> psycopg.Connection[tuple[object, ...]]:
        raw = real_connect(capability)
        sockets.append(raw)

        def refuse() -> None:
            raise OSError("driver close failed")

        raw.close = refuse  # type: ignore[method-assign]
        return raw

    rig.manager._connect = failing
    try:
        with rig.manager.session(A, PrincipalPurpose.READ) as session:
            _rows(session)
        assert rig.budget.snapshot().active == 1
        rig.manager.evict_idle()
        rig.manager.close()  # tries to close the socket: the driver refuses
        stats = rig.manager.stats()
        assert stats["uncertain"] == 1 and stats["sockets"] >= 1  # the unknown socket is not "0"
        assert rig.budget.snapshot().active == 1  # admission retained, not returned on a guess
        assert not sockets[0].closed
    finally:
        sockets[0].__class__.close(sockets[0])  # the test, not the pool, finally closes it


def test_pool_pg09_close_with_an_active_checkout_keeps_it_counted_until_its_socket_closes(
    world: World,
) -> None:
    rig = Rig(world, limit=2)
    session = rig.manager.checkout(A, PrincipalPurpose.READ)
    assert _rows(session) == ["A"]  # a live, checked-out socket
    rig.manager.close()
    stats = rig.manager.stats()
    assert stats["sockets"] == 1 and stats["in_use"] == 1 and stats["retired_pools"] == 1
    assert rig.budget.snapshot().active == 1
    assert _rows(session) == ["A"]  # the open work still completes; nothing was cut off
    session.close()  # last checked-out socket returns to a disposed pool and is physically closed
    final = rig.manager.stats()
    assert final["sockets"] == 0 and final["in_use"] == 0 and final["retired_pools"] == 0
    assert rig.budget.snapshot().active == 0
    assert rig.backends(world.a.login) == 0
