# ruff: noqa: E501
"""The shared scan budget on real PostgreSQL: two API instances (two limiter objects, one table) spend ONE per-actor
bucket, and the count survives an instance restart because it lives in `rate_windows`."""

from sbam_api.core.ratelimit import SharedBudget
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import migrate

pytest_plugins = ("test_project_tenant_root_postgres",)


def test_scan_bucket_is_shared_across_instances_and_survives_a_restart(root_db: str) -> None:
    migrate(root_db, "upgrade", "head")
    engine = create_engine(
        root_db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    sessions = sessionmaker(engine)
    first = SharedBudget(1000, 1000, lambda: sessions, scan_per_minute=3)
    second = SharedBudget(1000, 1000, lambda: sessions, scan_per_minute=3)
    assert (
        first.hit("s", "actor-1") == 0
        and second.hit("s", "actor-1") == 0
        and first.hit("s", "actor-1") == 0
    )
    assert (
        second.hit("s", "actor-1") > 0
    )  # the fourth hit of the minute, on the OTHER instance, is refused
    restarted = SharedBudget(1000, 1000, lambda: sessions, scan_per_minute=3)
    assert restarted.hit("s", "actor-1") > 0  # a fresh process still sees the spent bucket
    assert restarted.hit("s", "actor-2") == 0  # and another actor is unaffected
    engine.dispose()
