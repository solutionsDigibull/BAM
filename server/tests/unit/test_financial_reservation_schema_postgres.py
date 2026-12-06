"""Private0094 canonical migration and deferred-evidence guards, owned fixture only."""

import uuid

import psycopg
import pytest
from test_consumer_inbox_postgres import migrate

pytest_plugins = ("test_consumer_inbox_postgres",)
BEFORE, THIS = "0093_accounting_inbox", "0094_financial_reservations"
ACCOUNT, BUDGET = uuid.UUID(int=711), uuid.UUID(int=712)


def seed(inbox_db: str) -> None:
    with psycopg.connect(inbox_db) as conn:
        conn.execute(
            """INSERT INTO sbam.financial_accounts(id,provider,external_account_ref,
          verification_sha256) VALUES(%s,'synthetic','synthetic-account',%s)""",
            (ACCOUNT, "sha256:" + "a" * 64),
        )
        conn.execute(
            """INSERT INTO sbam.financial_budgets(id,financial_account_id,currency,
          cap,net_expense,held,policy_sha256,revision) VALUES(%s,%s,'USD',10,0,0,%s,1)""",
            (BUDGET, ACCOUNT, "sha256:" + "b" * 64),
        )


def test_financial_schema_pg01_canonical_upgrade_drift_private_acl_empty_roundtrip(
    inbox_db: str,
) -> None:
    migrate(inbox_db, "upgrade", THIS)
    migrate(inbox_db, "upgrade", "head")
    migrate(inbox_db, "check")
    migrate(inbox_db, "downgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert THIS in {r[0] for r in conn.execute("SELECT version_num FROM sbam.alembic_version")}
        assert conn.execute("""SELECT count(*) FROM pg_class c CROSS JOIN LATERAL
          aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
          WHERE c.relnamespace='sbam'::regnamespace AND c.relname IN
          ('financial_budgets','financial_reservations','financial_budget_events')
          AND a.grantee<>c.relowner""").fetchone() == (0,)
    migrate(inbox_db, "downgrade", BEFORE)
    migrate(inbox_db, "upgrade", THIS)
    migrate(inbox_db, "upgrade", "head")
    migrate(inbox_db, "check")
    migrate(inbox_db, "downgrade", THIS)


def test_financial_schema_pg02_nonempty_guard_retained_without_loss(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", THIS)
    seed(inbox_db)
    with pytest.raises(RuntimeError, match="nonempty"):
        migrate(inbox_db, "downgrade", BEFORE)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute("SELECT id,revision,cap FROM sbam.financial_budgets").fetchone() == (
            BUDGET,
            1,
            10,
        )
        assert THIS in {r[0] for r in conn.execute("SELECT version_num FROM sbam.alembic_version")}


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE sbam.financial_budgets SET held=1,revision=2",
        "UPDATE sbam.financial_budgets SET net_expense=1,revision=2",
        "UPDATE sbam.financial_budgets SET cap=100,revision=2",
        "DELETE FROM sbam.financial_budgets",
        "TRUNCATE sbam.financial_budgets CASCADE",
    ],
)
def test_financial_schema_pg03_projection_or_policy_cannot_change_without_evidence(
    inbox_db: str, statement: str
) -> None:
    migrate(inbox_db, "upgrade", THIS)
    seed(inbox_db)
    with pytest.raises(psycopg.errors.RaiseException), psycopg.connect(inbox_db) as conn:
        conn.execute(statement)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute(
            "SELECT revision,net_expense,held,cap FROM sbam.financial_budgets"
        ).fetchone() == (1, 0, 0, 10)


def test_financial_schema_pg04_busy_financial_parent_refuses_atomically(inbox_db: str) -> None:
    from sqlalchemy.exc import OperationalError

    migrate(inbox_db, "upgrade", BEFORE)
    with psycopg.connect(inbox_db) as conn:
        conn.execute("LOCK TABLE sbam.financial_accounts IN ROW EXCLUSIVE MODE")
        with pytest.raises(OperationalError, match="lock"):
            migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute(
            "SELECT to_regclass('sbam.financial_budgets'),version_num FROM sbam.alembic_version"
        ).fetchone() == (None, BEFORE)


def test_financial_schema_pg05_unknown_default_grant_refuses_before_creating(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", BEFORE)
    with psycopg.connect(inbox_db) as conn:
        conn.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA sbam GRANT SELECT ON TABLES TO PUBLIC")
    with pytest.raises(RuntimeError, match="default privileges"):
        migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute(
            "SELECT to_regclass('sbam.financial_budgets'),version_num FROM sbam.alembic_version"
        ).fetchone() == (None, BEFORE)


def test_financial_schema_pg06_collision_is_not_adopted(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", BEFORE)
    with psycopg.connect(inbox_db) as conn:
        conn.execute("CREATE TABLE sbam.financial_reservations(id integer PRIMARY KEY)")
        conn.execute("INSERT INTO sbam.financial_reservations VALUES(37)")
    with pytest.raises(RuntimeError, match="collision"):
        migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute("SELECT id FROM sbam.financial_reservations").fetchone() == (37,)
