"""0096 on real PostgreSQL: the legacy GUC policy is gone, the fixed barrier keeps working."""

import psycopg
import pytest
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.provisioning import install_barriers
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import DSN, migrate

pytest_plugins = ("test_project_tenant_root_postgres",)
BEFORE, THIS = "0095_merge_sow_verification", "0096_remove_guc_rls_policy"
TABLES = ("account_approvals", "identity_provisioning_operations")


def _state(
    conn: "psycopg.Connection[tuple[object, ...]]", table: str
) -> tuple[set[str], bool, bool]:
    policies: set[str] = {
        str(r[0])
        for r in conn.execute(
            "SELECT polname FROM pg_policy WHERE polrelid=%s::regclass", (f"sbam.{table}",)
        )
    }
    row = conn.execute(
        "SELECT relrowsecurity,relforcerowsecurity FROM pg_class WHERE oid=%s::regclass",
        (f"sbam.{table}",),
    ).fetchone()
    assert row is not None
    return policies, bool(row[0]), bool(row[1])


def test_guc_removal_pg01_plain_database_loses_the_policy_and_row_security(db: str) -> None:
    migrate(db, "upgrade", BEFORE)
    with psycopg.connect(db) as conn:
        for table in TABLES:  # 0079 left the GUC policy, ENABLE but not FORCE
            assert _state(conn, table) == ({"identity_scope"}, True, False)
    migrate(db, "upgrade", THIS)
    with psycopg.connect(db) as conn:
        for table in TABLES:
            assert _state(conn, table) == (set(), False, False)
    migrate(db, "downgrade", BEFORE)  # reviewed restore of exactly the 0079 shape
    with psycopg.connect(db) as conn:
        for table in TABLES:
            assert _state(conn, table) == ({"identity_scope"}, True, False)
    migrate(db, "upgrade", "head")


def test_guc_removal_pg02_with_a_fixed_barrier_the_identity_entry_replaces_it(db: str) -> None:
    migrate(db, "upgrade", BEFORE)
    assert DSN is not None
    with psycopg.connect(DSN, autocommit=True) as admin:
        assert (
            admin.execute("SELECT 1 FROM pg_roles WHERE rolname='bam_guard_owner'").fetchone()
            is None
        )
        admin.execute("CREATE ROLE bam_guard_owner NOLOGIN NOSUPERUSER NOBYPASSRLS")
    engine = create_engine(
        db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    try:
        with engine.begin() as conn:
            install_registry(conn)
            install_barriers(conn)  # barrier ANDed over the legacy permissive policy
        migrate(db, "upgrade", THIS)
        with psycopg.connect(db) as conn:
            for table in TABLES:
                policies, enabled, forced = _state(conn, table)
                assert "identity_scope" not in policies
                assert {"bam_fixed_scope", "bam_fixed_identity"} <= policies and enabled and forced
        with pytest.raises(RuntimeError, match="fixed tenant barrier installed"):
            migrate(db, "downgrade", BEFORE)
    finally:
        engine.dispose()
        with psycopg.connect(db, autocommit=True) as conn:
            conn.execute("DROP OWNED BY bam_guard_owner CASCADE")
        with psycopg.connect(DSN, autocommit=True) as admin:
            admin.execute("DROP ROLE bam_guard_owner")
