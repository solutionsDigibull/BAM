"""#440 PR A: the tenant and bypass settings plumbing, without Postgres (SQLite and fakes)."""

import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from sbam_api.core.conventions import ApiError
from sbam_api.db import ProjectOwned, TenantContext, TenantScopedRepository, tenant_guc
from sbam_api.db.base import NAMING_CONVENTION
from sbam_api.db.session import make_engine
from sbam_api.db.tenant_guc import TenantConflict, apply, platform_scope
from sqlalchemy import MetaData, String
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

TENANT_A, TENANT_B = uuid.uuid4(), uuid.uuid4()
PROJECT_1, PROJECT_2 = uuid.uuid4(), uuid.uuid4()


class _Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Gadget(ProjectOwned, _Base):
    __tablename__ = "gadgets"
    name: Mapped[str] = mapped_column(String(50))


class GadgetRepository(TenantScopedRepository[Gadget]):
    model = Gadget


@pytest.fixture
def session() -> Iterator[Session]:
    engine = make_engine("sqlite://")
    _Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


class FakeConnection:
    def __init__(self, dialect: str) -> None:
        self.dialect = SimpleNamespace(name=dialect)
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> None:
        self.calls.append((str(statement), params))


def test_440_the_settings_are_set_on_postgres_only() -> None:
    info = {"tenant_id": TENANT_A, "rls_bypass": True}
    pg, lite = FakeConnection("postgresql"), FakeConnection("sqlite")
    apply(pg, info)  # type: ignore[arg-type]
    apply(lite, info)  # type: ignore[arg-type]
    assert [c[0] for c in pg.calls] == [
        "SELECT set_config('app.tenant_id', :t, true)",
        "SELECT set_config('app.rls_bypass', 'on', true)",
    ]
    assert pg.calls[0][1] == {"t": str(TENANT_A)}
    assert lite.calls == []
    empty = FakeConnection("postgresql")
    apply(empty, {})  # type: ignore[arg-type]
    assert empty.calls == []  # nothing asked for: nothing set


def test_440_the_listener_runs_at_the_start_of_every_transaction(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(tenant_guc, "apply", lambda conn, info: seen.append(info.get("tenant_id")))
    GadgetRepository(session, TenantContext(TENANT_A, PROJECT_1))
    session.connection()  # first transaction
    session.commit()
    session.connection()  # the one after the commit
    session.rollback()
    session.connection()  # and after a rollback
    assert seen.count(TENANT_A) >= 3


def test_440_two_tenants_on_one_session_raise(session: Session) -> None:
    GadgetRepository(session, TenantContext(TENANT_A, PROJECT_1))
    GadgetRepository(session, TenantContext(TENANT_A, PROJECT_2))  # same tenant: fine
    with pytest.raises(TenantConflict):
        GadgetRepository(session, TenantContext(TENANT_B, PROJECT_1))
    assert session.info["tenant_id"] == TENANT_A


def test_440_a_platform_scope_may_walk_tenants_and_clears_on_exit(session: Session) -> None:
    with platform_scope(session, "test"):
        assert session.info["rls_bypass"] is True
        GadgetRepository(session, TenantContext(TENANT_A, PROJECT_1))
        GadgetRepository(session, TenantContext(TENANT_B, PROJECT_1))
    assert "rls_bypass" not in session.info


def test_440_a_platform_scope_clears_even_when_the_block_raises(session: Session) -> None:
    with pytest.raises(RuntimeError), platform_scope(session, "test"):
        raise RuntimeError("boom")
    assert "rls_bypass" not in session.info


def test_440_update_and_soft_delete_refuse_another_projects_row(session: Session) -> None:
    mine = GadgetRepository(session, TenantContext(TENANT_A, PROJECT_1))
    row = mine.add(Gadget(name="g"))
    other_project = GadgetRepository(session, TenantContext(TENANT_A, PROJECT_2))
    writes = (
        lambda: other_project.update(row, row.row_version),
        lambda: other_project.soft_delete(row),
    )
    for write in writes:
        with pytest.raises(ApiError) as err:
            write()
        assert err.value.status == 404
    assert row.deleted_at is None
    assert mine.update(row, row.row_version) is row  # its own project still can


def test_440_list_stops_at_the_page_size_unless_asked_for_all(session: Session) -> None:
    repo = GadgetRepository(session, TenantContext(TENANT_A, PROJECT_1))
    for i in range(105):
        repo.add(Gadget(name=f"g{i}"))
    assert len(repo.list()) == 100
    assert len(repo.list(limit=None)) == 105
