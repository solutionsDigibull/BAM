"""#440 PR A: the tenant and bypass settings plumbing, without Postgres (SQLite and fakes)."""

import uuid
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from sbam_api.core.conventions import ApiError
from sbam_api.db import ProjectOwned, TenantContext, TenantScopedRepository, tenant_guc
from sbam_api.db.base import NAMING_CONVENTION
from sbam_api.db.session import make_engine
from sbam_api.db.tenant_guc import apply, platform_scope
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


def test_440_the_last_tenant_bound_to_a_session_wins(session: Session) -> None:
    GadgetRepository(session, TenantContext(TENANT_A, PROJECT_1))
    GadgetRepository(session, TenantContext(TENANT_B, PROJECT_1))
    assert session.info["tenant_id"] == TENANT_B


def test_440_a_platform_scope_sets_the_flag_and_clears_it_on_exit(session: Session) -> None:
    with platform_scope(session, "test"):
        assert session.info["rls_bypass"] is True
    assert "rls_bypass" not in session.info


def test_440_a_platform_scope_clears_even_when_the_block_raises(session: Session) -> None:
    with pytest.raises(RuntimeError), platform_scope(session, "test"):
        raise RuntimeError("boom")
    assert "rls_bypass" not in session.info


def test_440_update_and_soft_delete_refuse_another_projects_row(session: Session) -> None:
    mine = GadgetRepository(session, TenantContext(TENANT_A, PROJECT_1))
    row = mine.add(Gadget(name="g"))
    other_project = GadgetRepository(session, TenantContext(TENANT_A, PROJECT_2))
    writes: tuple[Callable[[], object], ...] = (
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


# --- #440 part B: the sites that read or write without a repository ---------------------------


def test_440b_bind_if_unset_never_switches_a_bound_session(session: Session) -> None:
    tenant_guc.bind_tenant_if_unset(session, None)
    assert "tenant_id" not in session.info
    tenant_guc.bind_tenant_if_unset(session, TENANT_A)
    tenant_guc.bind_tenant_if_unset(session, TENANT_B)
    assert session.info["tenant_id"] == TENANT_A


def test_440b_the_audit_repository_binds_the_tenant_it_is_given(session: Session) -> None:
    from sbam_api.audit import repository as audit

    # SQLite has no audit_log here; the bind happens before the query, so the query error is fine.
    for call in (
        lambda: audit.find_by_key(session, TENANT_A, "x", "1", "k"),
        lambda: audit.entity_history(session, TENANT_A, "x", "1"),
        lambda: audit.search(session, TENANT_A, limit=1),
    ):
        session.info.clear()
        with pytest.raises(Exception):  # noqa: B017 - no audit_log table in this SQLite schema
            call()
        session.rollback()
        assert session.info["tenant_id"] == TENANT_A


def test_440b_the_idp_relay_runs_in_a_platform_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import UTC, datetime

    from sbam_api.identity import idp_sync

    reasons: list[str] = []
    seen: list[bool] = []

    class FakeSession:
        def __enter__(self) -> "FakeSession":
            return self

        def __exit__(self, *a: object) -> None:
            return None

        def rollback(self) -> None:
            return None

    def fake_scope(session: Any, reason: str) -> Any:
        from contextlib import nullcontext

        reasons.append(reason)
        return nullcontext()

    from sbam_api.db import platform_jobs

    monkeypatch.setattr(platform_jobs, "platform_scope", fake_scope)
    monkeypatch.setattr(
        idp_sync,
        "pending_idp_sync",
        lambda s, c, n: seen.append(True) or [],  # type: ignore[func-returns-value]
    )
    assert idp_sync.converge_pending(lambda: FakeSession(), None, datetime.now(UTC)) == (0, 0)  # type: ignore[arg-type]
    assert reasons == ["idp sync relay"] and seen == [True]  # legacy mode: one explicit scope
