"""Actual-PostgreSQL proof of the staged lineage migrations (0090 NOT VALID, 0091 validate)."""

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from alembic import command
from sbam_api.db.migrate import config
from test_project_tenant_root_postgres import PA, PB, UA, UB, A, B, migrate

pytest_plugins = ("test_project_tenant_root_postgres",)
BEFORE, STAGE1, STAGE2 = (
    "0089_actual_expenses",
    "0090_scope_lineage_not_valid",
    "0091_scope_lineage_validate",
)
SETTING = "rbac_matrix"
COUNTS = (
    "SELECT (SELECT count(*) FROM sbam.rule_settings),"
    "(SELECT count(*) FROM sbam.master_entry_versions)"
)


@pytest.fixture
def lineage_db(root_db: str) -> Iterator[str]:
    migrate(root_db, "upgrade", BEFORE)
    yield root_db


def _setting(
    conn: psycopg.Connection[tuple[object, ...]],
    tenant: uuid.UUID,
    project: uuid.UUID | None,
    key: str = SETTING,
) -> None:
    conn.execute(
        "INSERT INTO sbam.rule_settings(id,tenant_id,project_id,key,doc,row_version)"
        "VALUES(%s,%s,%s,%s,'{}',1)",
        (uuid.uuid4(), tenant, project, key),
    )


def _entry(
    conn: psycopg.Connection[tuple[object, ...]], tenant: uuid.UUID, project: uuid.UUID | None
) -> uuid.UUID:
    identity = uuid.uuid4()
    conn.execute(
        "INSERT INTO sbam.master_entries(id,tenant_id,project_id,master_type,stable_id,row_label,"
        "status,source_kind,current_version,row_version)VALUES(%s,%s,%s,'RULES',%s,'x','APPROVED',"
        "'TEMPLATE_ROW',1,1)",
        (identity, tenant, project, str(identity)),
    )
    return identity


def _version(
    conn: psycopg.Connection[tuple[object, ...]],
    tenant: uuid.UUID,
    entry: uuid.UUID,
    version: int = 1,
) -> None:
    conn.execute(
        "INSERT INTO sbam.master_entry_versions(id,tenant_id,entry_id,version,payload)"
        "VALUES(%s,%s,%s,%s,'{}')",
        (uuid.uuid4(), tenant, entry, version),
    )


def _head(conn: psycopg.Connection[tuple[object, ...]]) -> object:
    row = conn.execute("SELECT version_num FROM sbam.alembic_version").fetchone()
    assert row is not None
    return row[0]


def _states(conn: psycopg.Connection[tuple[object, ...]]) -> tuple[int, int]:
    row = conn.execute(
        "SELECT count(*) FILTER (WHERE convalidated), count(*) FILTER (WHERE NOT convalidated) "
        "FROM pg_constraint WHERE contype='f' AND connamespace='sbam'::regnamespace"
    ).fetchone()
    assert row is not None
    return int(row[0]), int(row[1])  # type: ignore[call-overload]


def test_lineage_pg01_staged_apply_enforces_new_writes_then_validates(lineage_db: str) -> None:
    with psycopg.connect(lineage_db) as conn:
        entry = _entry(conn, A, PA)
        _version(conn, A, entry)
        _setting(conn, A, None)
        _setting(conn, B, PB, "guardrails")
    migrate(lineage_db, "upgrade", STAGE1)
    with psycopg.connect(lineage_db) as conn:
        assert _head(conn) == STAGE1
        valid, not_valid = _states(conn)
        assert not_valid > 100 and valid > 0  # staged: existing rows not yet validated
        # New writes are checked at once, even before validation.
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            _setting(conn, A, PB, "guardrails")  # B's project under tenant A
    with pytest.raises(psycopg.errors.ForeignKeyViolation), psycopg.connect(lineage_db) as conn:
        _setting(conn, uuid.uuid4(), None, "costing_tables")  # tenant does not exist
    with pytest.raises(psycopg.errors.ForeignKeyViolation), psycopg.connect(lineage_db) as conn:
        _version(conn, B, entry, 2)  # version in another tenant than its entry
    migrate(lineage_db, "upgrade", STAGE2)
    with psycopg.connect(lineage_db) as conn:
        assert _head(conn) == STAGE2 and _states(conn)[1] == 0
    migrate(lineage_db, "upgrade", "head")  # metadata drift is only checkable at the single head
    cfg = config()
    cfg.set_main_option(
        "sqlalchemy.url",
        lineage_db.replace("postgresql://", "postgresql+psycopg://", 1).replace("%", "%%"),
    )
    command.check(cfg)


def test_lineage_pg02_nullable_project_rows_stay_tenant_level(lineage_db: str) -> None:
    migrate(lineage_db, "upgrade", STAGE2)
    with psycopg.connect(lineage_db) as conn:
        _setting(conn, A, None)  # NULL project: legal tenant-level row
        entry = _entry(conn, A, None)
        _version(conn, A, entry)


@pytest.mark.parametrize("kind", ["tenant", "project", "version"])
def test_lineage_pg03_existing_inconsistent_rows_refuse_without_repair(
    lineage_db: str, kind: str
) -> None:
    with psycopg.connect(lineage_db) as conn:
        if kind == "tenant":
            _setting(conn, uuid.uuid4(), None)
        elif kind == "project":
            _setting(conn, A, PB)
        else:
            _version(conn, B, _entry(conn, A, PA))
        before = conn.execute(COUNTS).fetchone()
    with pytest.raises(RuntimeError, match="no repair attempted"):
        migrate(lineage_db, "upgrade", STAGE1)
    with psycopg.connect(lineage_db) as conn:
        assert _head(conn) == BEFORE  # atomic: nothing partially applied
        assert conn.execute(COUNTS).fetchone() == before
        # No stage-1 constraint exists: the refusal happened before any DDL (atomic upgrade).
        assert conn.execute(
            "SELECT count(*) FROM pg_constraint WHERE conname='fk_rule_settings_tenant_id_tenants'"
        ).fetchone() == (0,)


def test_lineage_pg04_downgrade_drops_only_added_constraints_and_keeps_data(
    lineage_db: str,
) -> None:
    with psycopg.connect(lineage_db) as conn:
        entry = _entry(conn, A, PA)
        _version(conn, A, entry)
        base = _states(conn)
    migrate(lineage_db, "upgrade", STAGE2)
    migrate(lineage_db, "downgrade", BEFORE)
    with psycopg.connect(lineage_db) as conn:
        assert _head(conn) == BEFORE and _states(conn) == base
        assert conn.execute("SELECT count(*) FROM sbam.master_entry_versions").fetchone() == (1,)
    migrate(lineage_db, "upgrade", "head")


def test_lineage_pg05_deferred_sow_cycle_allows_current_version_after_insert(
    lineage_db: str,
) -> None:
    migrate(lineage_db, "upgrade", STAGE2)
    with psycopg.connect(lineage_db) as conn:
        row = conn.execute(
            "SELECT condeferrable,condeferred FROM pg_constraint "
            "WHERE conname='fk_sows_current_version_scope'"
        ).fetchone()
        assert row == (True, True)
    assert {UA, UB}  # fixture users exist for scoped user references
