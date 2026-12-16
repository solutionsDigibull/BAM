"""Actual PG: the 0106 JOB tables are part of the legacy-runtime gate, and the gate is NOT vacuous
for them.

A database migrated through head reaches the 0068 default privileges, so `sbam_app` really can
DML the JOB tables before `revoke_legacy_runtime`, and cannot after. A database WITHOUT the 0106
tables gives a boundary probe `found` of 5, not 7, which the boundary refuses
(identity/production_boundary.py).
"""

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from sbam_api.db.boundary_probe import probe_command_boundary
from sbam_api.identity.production_boundary import _NO_WRITE, _ROUTINES
from sbam_api.tenancy.provisioning import revoke_legacy_runtime
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import DSN, migrate

from .test_central_identity_security_pg import (
    _stack_up as _stack_up,  # owned PG, not the compose stack
)

pytest_plugins = ("test_project_tenant_root_postgres",)
JOB_TABLES = (
    "job_run_grants",
    "job_operations",
    "job_run_lineage",
    "job_spawn_policy",
    "job_system_scopes",
)
DML = ("INSERT", "UPDATE", "DELETE")


def _new_db(name_prefix: str) -> tuple[str, str]:
    assert DSN is not None
    name = f"{name_prefix}_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(DSN, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    url = make_url(DSN).set(database=name).render_as_string(hide_password=False)
    return name, url


def _drop_db(name: str) -> None:
    assert DSN is not None
    with psycopg.connect(DSN, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture(scope="module")
def head_url() -> Iterator[str]:
    """Migrated to head, with the runtime role present BEFORE migrating (0068 grants only then)."""
    assert DSN is not None
    created_role = False
    with psycopg.connect(DSN, autocommit=True) as admin:
        if not admin.execute("SELECT 1 FROM pg_roles WHERE rolname='sbam_app'").fetchone():
            admin.execute("CREATE ROLE sbam_app NOLOGIN")
            created_role = True
    name, url = _new_db("jobgrant_head")
    migrate(url, "upgrade", "head")
    try:
        yield url
    finally:
        _drop_db(name)
        if created_role:
            with psycopg.connect(DSN, autocommit=True) as admin:
                admin.execute("DROP ROLE IF EXISTS sbam_app")


def _privileges(conn: Any, table: str) -> dict[str, bool]:
    return {
        op: conn.execute(
            text("SELECT has_table_privilege('sbam_app', :t, :op)"),
            {"t": f"sbam.{table}", "op": op},
        ).scalar()
        for op in DML
    }


def test_job01_sbam_app_writes_the_job_tables_before_the_revoke_and_not_after(
    head_url: str,
) -> None:
    engine = create_engine(
        head_url.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    try:
        with engine.begin() as conn:
            for table in JOB_TABLES:
                granted = _privileges(conn, table)
                assert all(
                    granted.values()
                ), f"0068 default privileges did not reach {table}: {granted}"
            revoke_legacy_runtime(conn, "sbam_app")
        with engine.connect() as conn:
            for table in JOB_TABLES:
                revoked = _privileges(conn, table)
                assert not any(
                    revoked.values()
                ), f"sbam_app still writes {table} after the revoke: {revoked}"
    finally:
        engine.dispose()


def test_job02_a_database_without_the_0106_tables_fails_the_boundary_existence_check() -> None:
    """Migrated to 0105 (no JOB tables): the probe sees 5 of the 7 authority tables, so the
    boundary refuses."""
    assert len(_NO_WRITE) == 10 and set(JOB_TABLES) <= set(_NO_WRITE)
    name, url = _new_db("jobgrant_pre0106")
    try:
        migrate(url, "upgrade", "0105_auth_invalidation_horizon")
        engine = create_engine(
            url.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
        )
        try:
            with engine.connect() as conn:
                tx = conn.begin()
                session = Session(bind=conn)
                try:
                    row = probe_command_boundary(session, _NO_WRITE, _ROUTINES)
                    found = row[-1]
                    assert found == 5, f"expected the 5 pre-0106 tables, the probe saw {found}"
                    assert found != len(_NO_WRITE)  # production_boundary.py refuses on this
                finally:
                    tx.rollback()
        finally:
            engine.dispose()
    finally:
        _drop_db(name)
