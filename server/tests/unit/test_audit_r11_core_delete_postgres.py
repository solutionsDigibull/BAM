"""Audit R11: the legacy runtime role cannot DELETE users, tenants or projects (real PostgreSQL)."""

import os
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from alembic import command
from psycopg import sql
from sbam_api.db.migrate import config
from sqlalchemy.engine import make_url

DSN = os.environ.get("SCHEMA_CHECK_TEST_DSN")
pytestmark = pytest.mark.skipif(DSN is None, reason="SCHEMA_CHECK_TEST_DSN names no PostgreSQL")
CORE = ("users", "tenants", "projects")


def _migrate(url: str, direction: str, revision: str) -> None:
    cfg = config()
    cfg.set_main_option(
        "sqlalchemy.url",
        url.replace("postgresql://", "postgresql+psycopg://", 1).replace("%", "%%"),
    )
    getattr(command, direction)(cfg, revision)


def _can(url: str, table: str, privilege: str) -> bool:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "SELECT has_table_privilege('sbam_app', %s, %s)", (f"sbam.{table}", privilege)
        ).fetchone()
    return bool(row and row[0])


@pytest.fixture
def scratch() -> Iterator[str]:
    assert DSN is not None
    name = "r11_" + uuid.uuid4().hex[:12]
    made = False
    with psycopg.connect(DSN, autocommit=True) as conn:
        if not conn.execute("SELECT to_regrole('sbam_app') IS NOT NULL").fetchone()[0]:  # type: ignore[index]
            conn.execute("CREATE ROLE sbam_app NOLOGIN NOSUPERUSER NOBYPASSRLS")
            made = True
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield make_url(DSN).set(database=name).render_as_string(hide_password=False)
    finally:
        with psycopg.connect(DSN, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )
            if made:
                conn.execute("DROP ROLE IF EXISTS sbam_app")


def test_delete_is_revoked_on_core_tables_but_dml_remains(scratch: str) -> None:
    _migrate(scratch, "upgrade", "0101_audit_platform_idempotency")
    assert all(_can(scratch, t, "DELETE") for t in CORE)  # the 0068 default, before
    _migrate(scratch, "upgrade", "head")
    for table in CORE:
        assert not _can(scratch, table, "DELETE"), table
        assert all(_can(scratch, table, p) for p in ("SELECT", "INSERT", "UPDATE")), table
    assert _can(scratch, "upload_reservations", "DELETE")  # a reviewed hard-delete table keeps it


def test_downgrade_restores_the_previous_grant(scratch: str) -> None:
    _migrate(scratch, "upgrade", "head")
    _migrate(scratch, "downgrade", "0101_audit_platform_idempotency")
    assert all(_can(scratch, t, "DELETE") for t in CORE)
