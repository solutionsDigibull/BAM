"""Disposable PostgreSQL migration, immutability and RLS proof (#1375)."""

import importlib.util
import os
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import cast
from uuid import uuid4

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from identity_persistence import TENANT, approval
from sbam_api.db.base import Base
from sbam_api.db.migrate import config
from sbam_api.identity.approval_models import AccountApproval
from sbam_api.identity.provisioning_models import ProvisioningOperation
from sqlalchemy import Engine, MetaData, Table, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

pytestmark = pytest.mark.integration
TABLES = (cast(Table, AccountApproval.__table__), cast(Table, ProvisioningOperation.__table__))


def revision() -> ModuleType:
    path = (
        Path(__file__).parents[2]
        / "api/sbam_api/migrations/versions"
        / "0079_account_provisioning.py"
    )
    spec = importlib.util.spec_from_file_location("identity_revision", path)
    assert spec is not None and spec.loader is not None
    from importlib.util import module_from_spec

    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module", autouse=True)
def _stack_up() -> None:
    """This module needs its explicit PostgreSQL target, not the unrelated HTTP API."""
    value = os.environ.get("IDENTITY_PERSISTENCE_TEST_URL")
    if not value:
        pytest.skip("set IDENTITY_PERSISTENCE_TEST_URL for disposable PostgreSQL proof")
    engine = create_engine(value)
    try:
        assert engine.dialect.name == "postgresql"
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT 1")) == 1
    finally:
        engine.dispose()


@pytest.fixture
def database() -> Iterator[Engine]:
    value = os.environ.get("IDENTITY_PERSISTENCE_TEST_URL")
    if not value:
        pytest.skip("set IDENTITY_PERSISTENCE_TEST_URL for disposable PostgreSQL proof")
    url = make_url(value)
    name = "proof_1339_" + uuid4().hex
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    engine = create_engine(url.set(database=name), pool_size=3)
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE SCHEMA sbam"))
            with Operations.context(MigrationContext.configure(connection)):
                revision().upgrade()
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


def test_model_t01_upgrade_downgrade_upgrade_and_model_drift(database: Engine) -> None:
    assert ScriptDirectory.from_config(config()).get_heads() == ["0079_account_provisioning"]
    metadata = MetaData(schema="sbam", naming_convention=Base.metadata.naming_convention)
    for table in TABLES:
        table.to_metadata(metadata)
    with database.begin() as connection:
        context = MigrationContext.configure(connection, opts={"include_schemas": True})
        assert compare_metadata(context, metadata) == []
        with Operations.context(context):
            revision().downgrade()
            assert connection.scalar(text("SELECT to_regclass('sbam.account_approvals')")) is None
            assert (
                connection.scalar(text("SELECT to_regprocedure('sbam.protect_identity_binding()')"))
                is None
            )
            revision().upgrade()
        assert compare_metadata(context, metadata) == []


def test_model_t02_raw_sql_binding_changes_are_rejected(database: Engine) -> None:
    with Session(database) as session:
        row = approval()
        session.add(row)
        session.flush()
        identifier = row.id
        session.commit()
    with database.begin() as connection:
        with pytest.raises(IntegrityError, match="immutable"):
            connection.execute(
                text("UPDATE sbam.account_approvals SET actor_sub = 'changed' WHERE id=:id"),
                {"id": identifier},
            )


def test_model_t03_database_rls_rejects_wrong_tenant_and_platform(database: Engine) -> None:
    with Session(database) as session:
        for value in (approval(), approval(None)):
            session.add(value)
        session.commit()
    with database.begin() as connection:
        connection.execute(text("CREATE ROLE identity_reader NOLOGIN"))
        connection.execute(text("GRANT USAGE ON SCHEMA sbam TO identity_reader"))
        connection.execute(text("GRANT SELECT ON ALL TABLES IN SCHEMA sbam TO identity_reader"))
    try:
        with database.begin() as connection:
            connection.execute(text("SET LOCAL ROLE identity_reader"))
            assert connection.scalar(text("SELECT count(*) FROM sbam.account_approvals")) == 0
            connection.execute(
                text("SELECT set_config('app.tenant_id', :tenant, true)"), {"tenant": str(TENANT)}
            )
            assert connection.scalar(text("SELECT count(*) FROM sbam.account_approvals")) == 1
            connection.execute(
                text("SELECT set_config('app.tenant_id', :tenant, true)"), {"tenant": str(uuid4())}
            )
            assert connection.scalar(text("SELECT count(*) FROM sbam.account_approvals")) == 0
    finally:
        with database.begin() as connection:
            connection.execute(text("DROP OWNED BY identity_reader"))
            connection.execute(text("DROP ROLE identity_reader"))
