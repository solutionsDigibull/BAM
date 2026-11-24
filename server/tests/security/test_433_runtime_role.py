"""#433 PR1: the API and workers connect as `sbam_app`, a DML-only role (live Compose stack).

Run by `make test-int` (`pytest -m integration`); rbac-idor deselects it (no Postgres there).
The passwords come from the stack's env file like every integration test. In CI that file is
generated from compose/.env.example, so a missing SBAM_APP_DB_PASSWORD there fails, not skips.
"""

import os
import socket
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sbam_api.db.session import make_engine
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[3]
ENV_FILE = REPO / os.environ.get("ENV_FILE", "compose/.env")
PORT = int(os.environ.get("POSTGRES_PORT", 5432))
SCRATCH = f"t433_{uuid.uuid4().hex[:8]}"
INSUFFICIENT_PRIVILEGE = "42501"


def _env(name: str) -> str:
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{name}=") and line.split("=", 1)[1].strip():
                return line.split("=", 1)[1].strip()
    if os.environ.get("CI"):
        pytest.fail(f"{name} missing from {ENV_FILE}")
    pytest.skip(f"{name} is not set in {ENV_FILE} (add it, see compose/.env.example)")


def _engine(user: str, password_var: str) -> Engine:
    with socket.socket() as s:
        s.settimeout(1)
        if s.connect_ex(("127.0.0.1", PORT)) != 0:
            pytest.skip(f"no Postgres on 127.0.0.1:{PORT} (run `make up`, or set POSTGRES_PORT)")
    return make_engine(f"postgresql://{user}:{_env(password_var)}@127.0.0.1:{PORT}/sbam")


@pytest.fixture(scope="module")
def owner() -> Iterator[Engine]:
    eng = _engine("sbam", "SBAM_DB_PASSWORD")
    with (
        eng.begin() as c
    ):  # created by the owner AFTER the migration: proves the default privileges
        c.execute(text(f"CREATE TABLE sbam.{SCRATCH} (id int PRIMARY KEY, v text)"))
        c.execute(text(f"CREATE SEQUENCE sbam.{SCRATCH}_seq"))
    yield eng
    with eng.begin() as c:
        c.execute(text(f"DROP TABLE IF EXISTS sbam.{SCRATCH}"))
        c.execute(text(f"DROP SEQUENCE IF EXISTS sbam.{SCRATCH}_seq"))
    eng.dispose()


@pytest.fixture(scope="module")
def app(owner: Engine) -> Iterator[Engine]:
    eng = _engine("sbam_app", "SBAM_APP_DB_PASSWORD")
    yield eng
    eng.dispose()


def _denied(app: Engine, sql: str) -> None:
    with pytest.raises(DBAPIError) as err, app.begin() as c:
        c.execute(text(sql))
    assert getattr(err.value.orig, "sqlstate", None) == INSUFFICIENT_PRIVILEGE, err.value


def test_433_connects_as_the_runtime_role_without_superpowers(app: Engine) -> None:
    with app.connect() as c:
        row = c.execute(
            text(
                "SELECT current_user, rolsuper, rolcreatedb, rolcreaterole, rolinherit "
                "FROM pg_roles WHERE rolname = current_user"
            )
        ).one()
    assert tuple(row) == ("sbam_app", False, False, False, False)


def test_433_dml_and_nextval_work_on_a_table_created_after_the_grant(app: Engine) -> None:
    with app.connect() as c:
        c.execute(text(f"INSERT INTO sbam.{SCRATCH} (id, v) VALUES (1, 'a')"))  # noqa: S608
        c.execute(text(f"UPDATE sbam.{SCRATCH} SET v = 'b' WHERE id = 1"))  # noqa: S608
        assert c.execute(text(f"SELECT v FROM sbam.{SCRATCH}")).scalar_one() == "b"  # noqa: S608
        assert c.execute(text(f"SELECT nextval('sbam.{SCRATCH}_seq')")).scalar_one() == 1
        c.execute(text(f"DELETE FROM sbam.{SCRATCH}"))  # noqa: S608
        c.rollback()


def test_433_create_table_fails(app: Engine) -> None:
    _denied(app, "CREATE TABLE sbam.t433_ddl (id int)")
    _denied(app, "CREATE TABLE public.t433_ddl (id int)")


def test_433_cannot_disable_triggers(app: Engine) -> None:
    _denied(app, "ALTER TABLE sbam.audit_log DISABLE TRIGGER ALL")


@pytest.mark.parametrize("table", ["audit_log", "notification_outbox", SCRATCH])
def test_433_truncate_fails(app: Engine, table: str) -> None:
    _denied(app, f"TRUNCATE sbam.{table}")


def test_433_alembic_version_is_read_only(app: Engine) -> None:
    with app.connect() as c:
        assert c.execute(text("SELECT count(*) FROM sbam.alembic_version")).scalar_one() == 1
    _denied(app, "UPDATE sbam.alembic_version SET version_num = version_num")
    _denied(app, "DELETE FROM sbam.alembic_version")


def test_433_outbox_insert_referencing_audit_row_passes_the_fk_check(app: Engine) -> None:
    audit_id, tenant = uuid.uuid4(), uuid.uuid4()
    with app.connect() as c:  # rolled back: the test leaves no rows
        c.execute(
            text(
                "INSERT INTO sbam.audit_log (id, actor_id, action, entity_type, correlation_id) "
                "VALUES (:a, 'SYSTEM', 't433', 't433', 'c')"
            ),
            {"a": audit_id},
        )
        c.execute(
            text(
                "INSERT INTO sbam.notification_outbox (id, tenant_id, audit_id, type, payload) "
                "VALUES (:i, :t, :a, 't433', '{}')"
            ),
            {"i": uuid.uuid4(), "t": tenant, "a": audit_id},
        )
        c.rollback()
