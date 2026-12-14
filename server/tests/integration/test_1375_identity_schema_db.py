"""Disposable PostgreSQL migration, immutability and RLS proof (#1375)."""

import os
from collections.abc import Iterator
from typing import cast
from uuid import uuid4

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from identity_persistence import approval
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
        cfg = config()
        cfg.set_main_option(
            "sqlalchemy.url", engine.url.render_as_string(hide_password=False).replace("%", "%%")
        )
        command.upgrade(cfg, "head")
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


def test_model_t01_upgrade_downgrade_upgrade_and_model_drift(database: Engine) -> None:
    script = ScriptDirectory.from_config(config())
    assert len(script.get_heads()) == 1
    assert script.get_revision("0079_account_provisioning") is not None
    metadata = MetaData(schema="sbam", naming_convention=Base.metadata.naming_convention)
    for table in TABLES:
        table.to_metadata(metadata)

    def include_name(name: str | None, type_: str, _parent: object) -> bool:
        if type_ == "schema":
            return name == "sbam"
        return type_ != "table" or name in {table.name for table in TABLES}

    def assert_clean() -> None:
        with database.connect() as connection:
            context = MigrationContext.configure(
                connection, opts={"include_schemas": True, "include_name": include_name}
            )
            assert compare_metadata(context, metadata) == []

    assert_clean()
    cfg = config()
    cfg.set_main_option(
        "sqlalchemy.url", database.url.render_as_string(hide_password=False).replace("%", "%%")
    )
    command.downgrade(cfg, "0078_tenant_licenses")
    with database.connect() as connection:
        assert connection.scalar(text("SELECT to_regclass('sbam.account_approvals')")) is None
        assert (
            connection.scalar(text("SELECT to_regprocedure('sbam.protect_identity_binding()')"))
            is None
        )
    command.upgrade(cfg, "head")
    assert_clean()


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


def test_model_t03_no_policy_trusts_a_caller_settable_setting(database: Engine) -> None:
    """0096 removed the 0079 GUC policy: a caller-set `app.tenant_id` / `app.rls_bypass` must change
    NOTHING. Tenant isolation here is the fixed-LOGIN barrier, proven against real restricted
    principals in test_db_routing_on_postgres / test_platform_jobs_on_postgres."""
    with Session(database) as session:
        for value in (approval(), approval(None)):
            session.add(value)
        session.commit()
    with database.begin() as connection:
        policies = connection.scalars(
            text(
                "SELECT pg_get_expr(polqual,polrelid)"
                "||coalesce(pg_get_expr(polwithcheck,polrelid),'') "
                "FROM pg_policy WHERE polrelid IN "
                "('sbam.account_approvals'::regclass,'sbam.identity_provisioning_operations'::regclass)"
            )
        ).all()
        assert not any("app." in (p or "") for p in policies)
        connection.execute(text("CREATE ROLE identity_reader NOLOGIN"))
        connection.execute(text("GRANT USAGE ON SCHEMA sbam TO identity_reader"))
        connection.execute(text("GRANT SELECT ON ALL TABLES IN SCHEMA sbam TO identity_reader"))
    try:
        with database.begin() as connection:
            connection.execute(text("SET LOCAL ROLE identity_reader"))
            before = connection.scalar(text("SELECT count(*) FROM sbam.account_approvals"))
            connection.execute(text("SELECT set_config('app.rls_bypass', 'on', true)"))
            connection.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(uuid4())}
            )
            assert connection.scalar(text("SELECT count(*) FROM sbam.account_approvals")) == before
    finally:
        with database.begin() as connection:
            connection.execute(text("DROP OWNED BY identity_reader"))
            connection.execute(text("DROP ROLE identity_reader"))
