"""#1353 against the Compose Postgres: the rule_settings migration up, down and up again, and its
constraints. A scratch database is created and dropped. Needs `make up`."""

import uuid

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sbam_api.db.migrate import config
from sbam_api.db.session import make_engine
from sqlalchemy import pool, text
from sqlalchemy.exc import IntegrityError

from .test_db import url

pytestmark = pytest.mark.integration

REVISION = "0081_rule_settings"
INSERT = (
    "INSERT INTO sbam.rule_settings (id, tenant_id, project_id, key, doc, row_version) "
    "VALUES (:id, :tenant, :project, :key, '{}', 1)"
)


def test_1353_rule_settings_migration_up_down_up_and_constraints() -> None:
    db = f"sbam_1353_{uuid.uuid4().hex[:10]}"
    admin = make_engine(url("postgres", "postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{db}" OWNER sbam'))
    engine = make_engine(url(database=db), poolclass=pool.NullPool)
    previous = ScriptDirectory.from_config(config()).get_revision(REVISION).down_revision
    assert isinstance(previous, str)
    tenant = uuid.uuid4()

    def insert(key: str, project: uuid.UUID | None = None) -> None:
        with engine.begin() as conn:
            conn.execute(
                text(INSERT),
                {"id": uuid.uuid4(), "tenant": tenant, "project": project, "key": key},
            )

    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("DATABASE_URL", url(database=db))
            command.upgrade(config(), "head")
            insert("guardrails")
            insert("rbac_matrix")  # another key of the same tenant
            with pytest.raises(IntegrityError):  # a second tenant-level document of a key
                insert("guardrails")
            with pytest.raises(IntegrityError):  # a key not in the set
                insert("pricing")
            with pytest.raises(IntegrityError):  # a project override needs a real project
                insert("guardrails", uuid.uuid4())
            command.downgrade(config(), previous)  # this revision undoes itself
            with engine.connect() as conn:
                gone = conn.execute(text("SELECT to_regclass('sbam.rule_settings')")).scalar()
            assert gone is None
            command.upgrade(config(), "head")  # and up again
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)'))
        admin.dispose()
