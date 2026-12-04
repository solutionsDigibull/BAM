"""Catalog preflight acceptance inside the same explicit owned PG fixture as D02."""

import hashlib

import pytest
from sbam_api.tenancy.catalog_repository import collect_catalog
from test_fixed_login_security_postgres import World

pytest_plugins = ("test_fixed_login_security_postgres",)


def test_catalog_pg01_actual_rls_owner_roles_and_unqueried_scope(world: World) -> None:
    with world.engine.connect() as conn:
        report = collect_catalog(conn)
        assert not conn.in_transaction()
    data = report.decode()
    assert hashlib.sha256(report.json_text.encode()).hexdigest() == report.sha256
    connection = data["connection"][0]
    assert connection["transaction_read_only"] == "on"
    assert connection["transaction_isolation"] == "repeatable read"
    assert connection["authenticated_role"] == "harness_owner"
    table = next(x for x in data["relations"] if x["relname"] == "fixed_rows")
    assert table["relrowsecurity"] and table["relforcerowsecurity"]
    assert table["owner"] == "bam_guard_owner"
    role = next(x for x in data["roles"] if x["rolname"] == world.a.login)
    assert role["rolcanlogin"] and not role["rolsuper"] and not role["rolbypassrls"]
    assert data["scope"]["other_database_catalogs"].startswith("NOT QUERIED")


def test_catalog_pg02_no_secret_definition_or_customer_body_export(world: World) -> None:
    with world.engine.connect() as conn:
        report = collect_catalog(conn)
    data = report.decode()
    routine = next(x for x in data["routines"] if x["proname"] == "human_command")
    assert routine["prosecdef"] and len(routine["source_sha256"]) == 64
    assert "synthetic-only" not in report.json_text
    assert all("rolpassword" not in role for role in data["roles"])
    assert all("prosrc" not in row for row in data["routines"])
    policies = data["policies"]
    assert policies and all(row["using_sha256"] is not None for row in policies)


def test_catalog_pg03_existing_caller_transaction_is_not_modified(world: World) -> None:
    with world.engine.begin() as conn:
        before = conn.exec_driver_sql("SELECT txid_current()").scalar_one()
        with pytest.raises(ValueError, match="caller transaction"):
            collect_catalog(conn)
        assert conn.in_transaction()
        assert conn.exec_driver_sql("SELECT txid_current()").scalar_one() == before


def test_catalog_pg04_unbounded_password_expiry_is_metadata_not_datetime_overflow(
    world: World,
) -> None:
    from psycopg import sql

    with world.engine.begin() as conn:
        conn.exec_driver_sql(
            sql.SQL("ALTER ROLE {} VALID UNTIL 'infinity'")
            .format(sql.Identifier(world.a.login))
            .as_string()
        )
    with world.engine.connect() as conn:
        report = collect_catalog(conn).decode()
    role = next(row for row in report["roles"] if row["rolname"] == world.a.login)
    assert role["rolvaliduntil"] == "infinity"


def test_catalog_pg05_publication_triggers_views_and_dependencies_fingerprinted(
    world: World,
) -> None:
    with world.engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE VIEW public.catalog_probe WITH(security_barrier=true) AS "
            "SELECT tenant_id,payload FROM public.fixed_rows"
        )
        conn.exec_driver_sql(
            "CREATE FUNCTION public.catalog_trigger() RETURNS trigger LANGUAGE plpgsql "
            "AS $$ BEGIN NEW.payload := 'DO_NOT_EXPORT_TRIGGER_BODY'; RETURN NEW; END $$; "
            "CREATE TRIGGER catalog_probe_trigger BEFORE INSERT ON public.fixed_rows "
            "FOR EACH ROW EXECUTE FUNCTION public.catalog_trigger()"
        )
    with world.engine.connect() as conn:
        report = collect_catalog(conn)
    data = report.decode()
    trigger = next(row for row in data["triggers"] if row["tgname"] == "catalog_probe_trigger")
    assert not trigger["tgisinternal"] and trigger["tgenabled"] == "O"
    assert len(trigger["definition_sha256"]) == 64
    view = next(row for row in data["relations"] if row["relname"] == "catalog_probe")
    assert any(row["relation_oid"] == view["oid"] for row in data["view_definitions"])
    assert any(
        row["relation_oid"] == view["oid"] and row["referenced_oid"] == trigger["relation_oid"]
        for row in data["rewrite_dependencies"]
    )
    assert "DO_NOT_EXPORT_TRIGGER_BODY" not in report.json_text
    assert any(row["extname"] == "plpgsql" for row in data["extensions"])
