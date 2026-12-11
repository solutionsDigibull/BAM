# ruff: noqa: F811, E501
"""Routine drift in BOTH directions on the real routing-ON fixture: nothing installed differs from the reviewed
source; a tampered body and a planted extra routine in an authority schema are both detected."""

from joined_pg_harness import World, world  # noqa: F401
from sbam_api.db.routine_registry import routine_drift
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url


def _owner(world: World):  # type: ignore[no-untyped-def]
    return create_engine(make_url(world.dsn).set(drivername="postgresql+psycopg", database=world.database).render_as_string(hide_password=False))


def test_drift01_installed_routines_equal_reviewed_source_then_tamper_and_plant_are_detected(world: World) -> None:
    engine = _owner(world)
    with engine.connect() as c:
        base = routine_drift(c)
        assert base.changed == () and base.unexpected == (), base
        assert "bam_auth.apply_lease_mutation_v1" not in base.missing
    with engine.begin() as c:
        c.exec_driver_sql(
            "CREATE FUNCTION bam_auth.planted_v1() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$"
        )
        src = c.exec_driver_sql(
            "SELECT pg_get_functiondef(p.oid) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
            "WHERE n.nspname='bam_auth' AND p.proname='caller_tenant_v1'"
        ).scalar_one()
        c.exec_driver_sql(src.replace("RETURNS uuid", "RETURNS uuid", 1).replace("BEGIN", "BEGIN\n -- tampered", 1)
                          if "BEGIN" in src else src.replace("SELECT", "SELECT /*tampered*/", 1))
    try:
        with engine.connect() as c:
            d = routine_drift(c)
        assert "bam_auth.planted_v1" in d.unexpected
        assert "bam_auth.caller_tenant_v1" in d.changed
    finally:
        with engine.begin() as c:
            c.exec_driver_sql("DROP FUNCTION IF EXISTS bam_auth.planted_v1()")
    engine.dispose()


def test_drift02_registry_is_regenerated_from_the_routines_own_ddl() -> None:
    """The registry is a review artifact: every routine DDL the installers run yields exactly one digest, and
    the digest is of the body the installer will store (a legitimate change shows up as a new digest)."""
    from sbam_api.db.auth_lease_sql import lease_reviewed_body
    from sbam_api.db.routine_registry import digest, reviewed_routines

    reg = reviewed_routines()
    assert reg[("bam_auth", "apply_lease_mutation_v1")] == digest(lease_reviewed_body())
    assert len(reg) >= 35 and all(len(d) == 64 for d in reg.values())
