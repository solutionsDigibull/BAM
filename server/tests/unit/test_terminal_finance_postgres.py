"""Prepared0096 actual-PG tests. Require exact independently owned synthetic fixture."""

import psycopg
import pytest
from sqlalchemy.exc import OperationalError
from test_consumer_inbox_postgres import migrate

pytest_plugins = ("test_consumer_inbox_postgres",)
BEFORE, THIS = "0095_llm_admission_foundation", "0096_terminal_finance_resolution"


def test_terminal_pg01_canonical_private_upgrade_drift_empty_roundtrip(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute("SELECT version_num FROM sbam.alembic_version").fetchone() == (THIS,)
        assert (
            conn.execute("""SELECT count(*) FROM pg_proc p
          CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
          WHERE p.pronamespace='bam_finance'::regnamespace AND a.grantee<>p.proowner""").fetchone()
            == (0,)
        )
        assert conn.execute("""SELECT count(*) FROM pg_class c
          CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
          WHERE c.relnamespace='sbam'::regnamespace AND c.relname IN
          ('financial_verifier_enrollments','financial_terminal_resolutions',
           'financial_resolution_attempts','financial_resolution_effects',
           'financial_resolution_conflicts','financial_resolution_outbox')
          AND a.grantee<>c.relowner""").fetchone() == (0,)
    # Drift is only defined at the chain head, and successors exist: check there, after the
    # structural assertions above were made at THIS (never relaxed).
    migrate(inbox_db, "upgrade", "head")
    migrate(inbox_db, "check")
    migrate(inbox_db, "downgrade", BEFORE)
    migrate(inbox_db, "upgrade", THIS)
    migrate(inbox_db, "upgrade", "head")
    migrate(inbox_db, "check")


def test_terminal_pg02_busy_financial_parent_refuses_atomically(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", BEFORE)
    with psycopg.connect(inbox_db) as conn:
        conn.execute("LOCK TABLE sbam.financial_accounts IN ROW EXCLUSIVE MODE")
        with pytest.raises(OperationalError, match="lock"):
            migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute(
            "SELECT to_regnamespace('bam_finance'),version_num FROM sbam.alembic_version"
        ).fetchone() == (None, BEFORE)


def test_terminal_pg03_namespace_collision_is_not_adopted(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", BEFORE)
    with psycopg.connect(inbox_db) as conn:
        conn.execute("CREATE SCHEMA bam_finance")
        conn.execute("CREATE TABLE bam_finance.keep(id int)")
        conn.execute("INSERT INTO bam_finance.keep VALUES(9)")
    with pytest.raises(RuntimeError, match="collision"):
        migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute("SELECT id FROM bam_finance.keep").fetchone() == (9,)


def test_terminal_pg04_unknown_default_acl_refuses_before_creation(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", BEFORE)
    with psycopg.connect(inbox_db) as conn:
        conn.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA sbam GRANT SELECT ON TABLES TO PUBLIC")
    with pytest.raises(RuntimeError, match="default privileges"):
        migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute(
            "SELECT to_regnamespace('bam_finance'),version_num FROM sbam.alembic_version"
        ).fetchone() == (None, BEFORE)


def test_terminal_pg05_parent_guard_drift_is_not_overwritten(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", BEFORE)
    with psycopg.connect(inbox_db) as conn:
        conn.execute("""CREATE OR REPLACE FUNCTION sbam.guard_financial_reservation()
          RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END $$""")
    with pytest.raises(RuntimeError, match="guard drift"):
        migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute(
            "SELECT to_regnamespace('bam_finance'),version_num FROM sbam.alembic_version"
        ).fetchone() == (None, BEFORE)


def test_terminal_pg06_restricted_actual_login_has_no_execute_or_raw_finance_dml(
    inbox_db: str,
) -> None:
    import uuid

    from psycopg import sql
    from sqlalchemy.engine import make_url

    migrate(inbox_db, "upgrade", THIS)
    role = "terminal_probe_" + uuid.uuid4().hex
    created = False
    try:
        with psycopg.connect(inbox_db) as conn:
            conn.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                    "NOBYPASSRLS NOINHERIT"
                ).format(sql.Identifier(role))
            )
        created = True
        probe = make_url(inbox_db).set(username=role).render_as_string(hide_password=False)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), psycopg.connect(probe) as conn:
            conn.execute("SELECT bam_finance.apply_terminal_v1(%s)", (uuid.uuid4(),))
        with psycopg.connect(inbox_db) as conn:
            # Deliberately grant schema USAGE ONLY in this owned fixture: function/DML must
            # still be denied independently of the initial schema barrier.
            conn.execute(
                sql.SQL("GRANT USAGE ON SCHEMA bam_finance,sbam TO {}").format(sql.Identifier(role))
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege), psycopg.connect(probe) as conn:
            conn.execute("SELECT bam_finance.apply_terminal_v1(%s)", (uuid.uuid4(),))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), psycopg.connect(probe) as conn:
            conn.execute("SELECT id FROM sbam.financial_terminal_resolutions")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), psycopg.connect(probe) as conn:
            conn.execute(
                "INSERT INTO sbam.financial_verifier_enrollments(authority_id,generation) "
                "VALUES(%s,1)",
                (uuid.uuid4(),),
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege), psycopg.connect(probe) as conn:
            conn.execute("SET ROLE harness_owner")
    finally:
        if created:
            with psycopg.connect(inbox_db) as conn:
                conn.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
                conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def test_terminal_pg07_retained_enrollment_blocks_nonempty_downgrade(inbox_db: str) -> None:
    import uuid
    from datetime import UTC, datetime, timedelta

    migrate(inbox_db, "upgrade", THIS)
    account, authority, audit = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    now = datetime.now(UTC)
    with psycopg.connect(inbox_db) as conn:
        conn.execute(
            "INSERT INTO sbam.financial_accounts(id,provider,external_account_ref,"
            "verification_sha256) "
            "VALUES(%s,'synthetic-fixture','synthetic-fixture',%s)",
            (account, "sha256:" + "a" * 64),
        )
        conn.execute(
            "INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id) "
            "VALUES(%s,'SYSTEM','FINANCE_VERIFIER_ENROLLED','financial_verifier_enrollments',%s,'fixture')",
            (audit, str(authority) + ":1"),
        )
        conn.execute(
            "INSERT INTO sbam.financial_verifier_enrollments(authority_id,generation,"
            "financial_account_id,verifier_kind,key_version,can_bound,can_terminal,valid_from,"
            "valid_until,evidence_sha256,audit_id) "
            "VALUES(%s,1,%s,'SYNTHETIC_ONLY','fixture/v1',false,true,%s,%s,%s,%s)",
            (
                authority,
                account,
                now - timedelta(seconds=1),
                now + timedelta(seconds=120),
                "sha256:" + "b" * 64,
                audit,
            ),
        )
    with pytest.raises(RuntimeError, match="nonempty"):
        migrate(inbox_db, "downgrade", BEFORE)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute(
            "SELECT authority_id,generation,key_version FROM sbam.financial_verifier_enrollments"
        ).fetchone() == (authority, 1, "fixture/v1")
        assert conn.execute("SELECT version_num FROM sbam.alembic_version").fetchone() == (THIS,)
