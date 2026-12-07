"""The legacy runtime role `sbam_app` is OPTIONAL for the evidence migrations 0087, 0088, 0089.

These migrations always revoke PUBLIC and revoke `sbam_app` ONLY when that role exists. They never
create a role, swallow an error or relax an owner/ACL refusal. Runs on any PostgreSQL the suite is
given (CI's ephemeral service container as well as the owned local instance): it makes its own
scratch databases and, when it has to, a temporary cluster role that it drops again.
"""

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
pytestmark = pytest.mark.skipif(
    DSN is None, reason="SCHEMA_CHECK_TEST_DSN names no scratch PostgreSQL"
)
BEFORE = "0086_object_source_scope"
TABLES = (
    "metering_producers",
    "usage_observations",
    "usage_conflicts",
    "metering_outbox",
    "financial_accounts",
    "usage_price_versions",
    "dispatch_price_bindings",
    "producer_financial_bindings",
    "expense_events",
    "expense_postings",
    "expense_conflicts",
    "expense_receipts",
    "expense_outbox",
)


def migrate(url: str, direction: str, revision: str = "head") -> None:
    cfg = config()
    cfg.set_main_option(
        "sqlalchemy.url",
        url.replace("postgresql://", "postgresql+psycopg://", 1).replace("%", "%%"),
    )
    if direction == "check":
        command.check(cfg)
    else:
        getattr(command, direction)(cfg, revision)


def _role_exists(conn: "psycopg.Connection[tuple[object, ...]]") -> bool:
    return bool(conn.execute("SELECT to_regrole('sbam_app') IS NOT NULL").fetchone()[0])  # type: ignore[index]


@pytest.fixture
def scratch() -> Iterator[str]:
    assert DSN is not None
    name = "role_opt_" + uuid.uuid4().hex[:12]
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield make_url(DSN).set(database=name).render_as_string(hide_password=False)
    finally:
        with psycopg.connect(DSN, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )


def _public_grants(url: str) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace, "
            "LATERAL aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a "
            "WHERE n.nspname='sbam' AND c.relname = ANY(%s) AND a.grantee = 0",
            (list(TABLES),),
        ).fetchone()
        assert row is not None
        return int(row[0])


def test_role_absent_fresh_upgrade_succeeds_revokes_public_and_creates_no_role(
    scratch: str,
) -> None:
    assert DSN is not None
    with psycopg.connect(DSN, autocommit=True) as conn:
        if _role_exists(conn):
            pytest.skip(
                "sbam_app exists on this instance; the absent-role case needs a bare cluster"
            )
    migrate(scratch, "upgrade")  # CI's bare PostgreSQL has no sbam_app: this used to raise
    assert _public_grants(scratch) == 0  # PUBLIC is ALWAYS revoked
    with psycopg.connect(DSN, autocommit=True) as conn:
        assert not _role_exists(conn)  # and the migration did not invent a privileged role
    migrate(scratch, "check")  # the model and the migrated schema still agree


def test_role_present_restricted_role_has_explicit_no_access_and_the_chain_round_trips(
    scratch: str,
) -> None:
    assert DSN is not None
    created = False
    with psycopg.connect(DSN, autocommit=True) as conn:
        if not _role_exists(conn):
            conn.execute("CREATE ROLE sbam_app NOLOGIN NOSUPERUSER NOBYPASSRLS")
            created = True
    try:
        migrate(scratch, "upgrade")
        with psycopg.connect(scratch) as conn:
            leaked = [
                t
                for t in TABLES
                for p in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES")
                if conn.execute(
                    "SELECT has_table_privilege('sbam_app', %s, %s)", (f"sbam.{t}", p)
                ).fetchone()
                == (True,)
            ]
            assert leaked == []  # the role exists and is EXPLICITLY denied (default grants undone)
        assert _public_grants(scratch) == 0
        migrate(scratch, "downgrade", BEFORE)  # the same chain goes down...
        migrate(scratch, "upgrade")  # ...and up again with the role still present
        migrate(scratch, "check")
        assert _public_grants(scratch) == 0
    finally:
        if created:
            with psycopg.connect(DSN, autocommit=True) as conn:
                conn.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                        sql.Identifier(make_url(scratch).database or "")
                    )
                )
                conn.execute("DROP ROLE IF EXISTS sbam_app")
