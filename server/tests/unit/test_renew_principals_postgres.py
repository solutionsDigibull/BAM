# ruff: noqa: E501
"""Principal renewal on REAL PostgreSQL (isolated scratch cluster): success, partial failure and rollback, concurrent
renewal, and routing publication (scripts/routing/renew_principals.py).

Needs a throwaway cluster the test may create databases and roles in: BAM_RENEW_TEST_DSN=postgresql://postgres:<pw>@host:port/postgres
(skipped otherwise). Never point it at a real deployment: it creates and drops `bam_guard_owner`, `bam_platform_owner` and
`bt_*` roles.
"""

import importlib.util
import json
import os
import sys
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from alembic import command
from psycopg import sql
from sbam_api.db.migrate import config as alembic_config
from sbam_api.db.session import make_engine
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_api.tenancy.provisioning import (
    install_barriers,
    provision_principal,
    revoke_legacy_runtime,
    write_local_routing,
)
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts" / "routing"))
spec = importlib.util.spec_from_file_location("renew_principals_pg", ROOT / "scripts" / "routing" / "renew_principals.py")
assert spec and spec.loader
renew = importlib.util.module_from_spec(spec)
sys.modules["renew_principals_pg"] = renew
spec.loader.exec_module(renew)

OWNER_PW = "OwnerPw-scratch-1"
TENANTS = [uuid.uuid4(), uuid.uuid4()]


class World:
    def __init__(self, dsn: str, db: str, out: Path) -> None:
        self.dsn, self.db, self.out = dsn, db, out
        url = make_url(dsn)
        self.host, self.port = url.host, url.port

    def root(self) -> "psycopg.Connection[tuple[Any, ...]]":
        return psycopg.connect(make_url(self.dsn).set(database=self.db).render_as_string(hide_password=False), autocommit=True)

    def run(self, *extra: str) -> int:
        argv = ["renew", "--out", str(self.out), "--host", str(self.host), "--port", str(self.port), "--db", self.db,
                "--owner", "sbam_t", "--valid-days", "30", "--renew-before-days", "7", *extra]
        old = sys.argv
        sys.argv = argv
        try:
            return int(renew.main())
        finally:
            sys.argv = old

    def bindings(self) -> list[tuple[int, str, str]]:
        with self.root() as c:
            return c.execute(
                "SELECT credential_generation, state, role_name FROM bam_guard.principal_bindings ORDER BY 1, 3"
            ).fetchall()

    def routing_logins(self) -> set[str]:
        return {b["login"] for b in json.loads((self.out / "routing.json").read_text())["bindings"]}


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    dsn = os.environ.get("BAM_RENEW_TEST_DSN")
    if dsn is None:
        pytest.skip("no isolated scratch PostgreSQL (BAM_RENEW_TEST_DSN)")
    from install_privileges import with_install_privileges
    from sbam_api.db.platform_sql import OWNER as platform_owner

    db = "renew_" + uuid.uuid4().hex[:10]
    with psycopg.connect(dsn, autocommit=True) as root:
        drop_scratch_roles(root)
        root.execute("CREATE ROLE bam_guard_owner NOLOGIN NOSUPERUSER NOBYPASSRLS")
        if not root.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (platform_owner,)).fetchone():
            root.execute(f'CREATE ROLE "{platform_owner}" NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS')
        root.execute(sql.SQL("CREATE ROLE sbam_t LOGIN PASSWORD {} NOSUPERUSER").format(sql.Literal(OWNER_PW)))
        root.execute(sql.SQL("CREATE DATABASE {} OWNER sbam_t").format(sql.Identifier(db)))
    base = make_url(dsn)
    owner_url = base.set(database=db, username="sbam_t", password=OWNER_PW)
    sa_url = owner_url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
    cfg = alembic_config()
    cfg.set_main_option("sqlalchemy.url", sa_url.replace("%", "%%"))
    command.upgrade(cfg, "head")
    out = tmp_path / "routing"
    seeded: list[tuple[Any, str]] = []

    def seed() -> None:
        engine = make_engine(sa_url, poolclass=NullPool)
        try:
            with engine.begin() as conn:
                install_registry(conn)
                for i, t in enumerate(TENANTS):
                    conn.exec_driver_sql(
                        "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES(%s,%s,'ACTIVE',1)", (t, f"T{i}")
                    )
                install_barriers(conn)
                revoke_legacy_runtime(conn)
                for t in TENANTS:
                    for purpose in (PrincipalPurpose.READ, PrincipalPurpose.COMMAND):
                        seeded.append(
                            provision_principal(
                                conn, tenant_id=t, purpose=purpose, generation=1, database=db,
                                valid_until=datetime.now(UTC) + timedelta(seconds=2), operation_id=uuid.uuid4(),
                            )
                        )
        finally:
            engine.dispose()

    with psycopg.connect(dsn, autocommit=True) as root:
        with_install_privileges(root, "sbam_t", platform_owner, seed)
    write_local_routing(out, seeded, host=str(base.host), port=int(base.port or 5432), sslmode="disable")  # type: ignore[arg-type]
    time.sleep(3)  # generation 1 has expired
    monkeypatch.setenv("POSTGRES_PASSWORD", str(base.password))
    monkeypatch.setenv("SBAM_DB_PASSWORD", OWNER_PW)
    w = World(dsn, db, out)
    try:
        yield w
    finally:
        with psycopg.connect(dsn, autocommit=True) as root:
            root.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(db)))
            drop_scratch_roles(root)


def drop_scratch_roles(root: "psycopg.Connection[tuple[Any, ...]]") -> None:
    """The cluster is throwaway: remove every database and role these tests (and the install) create."""
    for (database,) in root.execute("SELECT datname FROM pg_database WHERE datname LIKE 'renew\\_%'").fetchall():
        root.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(database)))
    for pattern in ("bt\\_%", "bam\\_rt\\_%", "bam\\_%\\_rt", "sbam\\_t"):
        for (role,) in root.execute("SELECT rolname FROM pg_roles WHERE rolname LIKE %s", (pattern,)).fetchall():
            root.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
            root.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
    for role in ("bam_guard_owner", "bam_platform_owner"):
        root.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))


def backup(tmp_path: Path) -> str:
    d = tmp_path / "backup"
    d.mkdir(exist_ok=True)
    (d / "sbam.dump").write_text("x")
    return str(d)


def owner_can_create_roles(w: World) -> bool:
    with w.root() as c:
        return bool(c.execute("SELECT rolcreaterole FROM pg_roles WHERE rolname='sbam_t'").fetchone()[0])  # type: ignore[index]


def test_renewal_issues_generation_2_retires_generation_1_and_publishes_routing(world: World, tmp_path: Path) -> None:
    assert world.run() == 2  # --check: due, read-only
    assert {s for _, s, _ in world.bindings()} == {"ACTIVE"}
    assert world.run("--apply", "--backup-path", backup(tmp_path)) == 0
    rows = world.bindings()
    assert [(g, s) for g, s, _ in rows if g == 1] == [(1, "RETIRED")] * 4
    assert [(g, s) for g, s, _ in rows if g == 2] == [(2, "ACTIVE")] * 4
    assert world.routing_logins() == {n for g, _, n in rows if g == 2}
    assert all((world.out / "secrets" / n).stat().st_mode & 0o777 == 0o600 for n in world.routing_logins())
    assert not owner_can_create_roles(world)  # install-time privileges are revoked again
    with world.root() as c:  # retired logins cannot sign in, and none was dropped
        assert c.execute("SELECT count(*) FROM pg_roles WHERE rolname LIKE 'bt\\_%' AND NOT rolcanlogin").fetchone() == (4,)
    assert world.run() == 0  # idempotent: nothing is due now


def test_partial_failure_rolls_back_everything_and_leaves_old_state(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sbam_api.tenancy.provisioning as prov

    real, calls = prov.provision_principal, {"n": 0}

    def flaky(*a: Any, **k: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("simulated failure on the third principal")
        return real(*a, **k)

    monkeypatch.setattr(prov, "provision_principal", flaky)
    before_routing, before_rows = world.routing_logins(), world.bindings()
    with pytest.raises(RuntimeError, match="third principal"):
        world.run("--apply", "--backup-path", backup(tmp_path))
    assert world.bindings() == before_rows  # no generation-2 row
    assert world.routing_logins() == before_routing  # nothing published
    with world.root() as c:
        assert c.execute("SELECT count(*) FROM pg_roles WHERE rolname LIKE 'bt\\_%2'").fetchone() == (0,)  # no role left behind
    assert not owner_can_create_roles(world)  # privileges revoked even though the run failed


def test_a_concurrent_renewal_is_refused_and_changes_nothing(world: World, tmp_path: Path) -> None:
    before = world.bindings()
    with psycopg.connect(make_url(world.dsn).set(database=world.db).render_as_string(hide_password=False), autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", (renew.LOCK_KEY,))
        assert world.run("--apply", "--backup-path", backup(tmp_path)) == 3
    assert world.bindings() == before
    assert world.run("--apply", "--backup-path", backup(tmp_path)) == 0  # the lock is released with the holder's session


def test_interrupted_retirement_is_completed_by_the_next_run_and_routing_never_lacks_a_login(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sbam_api.tenancy.principal_registry as registry

    def boom(*a: Any, **k: Any) -> None:
        raise RuntimeError("simulated crash while retiring")

    real = registry.retire_principal
    monkeypatch.setattr(registry, "retire_principal", boom)
    with pytest.raises(RuntimeError, match="retiring"):
        world.run("--apply", "--backup-path", backup(tmp_path))
    rows = world.bindings()
    assert [g for g, s, _ in rows if s == "ACTIVE" and g == 2] == [2] * 4  # new generation issued
    assert [g for g, s, _ in rows if s == "ACTIVE" and g == 1] == [1] * 4  # old one not retired yet
    logins = world.routing_logins()  # published BEFORE the retirement: both generations routable, newest wins
    assert {n for g, _, n in rows if g == 2} <= logins
    assert not owner_can_create_roles(world)
    monkeypatch.setattr(registry, "retire_principal", real)
    assert world.run() == 2  # the superseded generation shows up as due (an ALERT), not silently forgotten
    assert world.run("--apply", "--backup-path", backup(tmp_path)) == 0
    rows = world.bindings()
    assert {(g, s) for g, s, _ in rows} == {(1, "RETIRED"), (2, "ACTIVE")}
    assert world.routing_logins() == {n for g, _, n in rows if g == 2}
    assert world.run() == 0
