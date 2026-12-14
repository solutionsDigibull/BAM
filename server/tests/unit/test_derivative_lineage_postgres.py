"""Derived-data lineage on real PostgreSQL: two real connections race publication against source
deletion through the application repository; the constraints are the database's own."""

import threading
import uuid
from typing import Any

import pytest
from sbam_api.db.repository import TenantContext
from sbam_api.llm.models import SOURCE_DOCUMENT_VERSION, LlmDerivative, LlmSourceEpoch
from sbam_api.llm.repository import LlmDerivativeRepository
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from test_llm_derivatives_postgres import (
    DSN,
    OTHER,
    PROJECT,
    PROJECT_OTHER,
    TENANT,
    Db,
    values,
)

pytest_plugins = ("test_llm_derivatives_postgres",)
pytestmark = pytest.mark.skipif(
    DSN is None, reason="SCHEMA_CHECK_TEST_DSN names no scratch PostgreSQL"
)
SOURCE = (SOURCE_DOCUMENT_VERSION, str(uuid.uuid4()))


def repo(session: Any, tenant: uuid.UUID = TENANT) -> LlmDerivativeRepository:
    return LlmDerivativeRepository(session, TenantContext(tenant, None))


def count(llm_pg: Db) -> int:
    with llm_pg.sessions() as s:
        return int(s.scalar(select(func.count()).select_from(LlmDerivative)) or 0)


def test_lineage_pg01_publication_in_flight_makes_a_deletion_wait_then_remove_the_answer(
    llm_pg: Db,
) -> None:
    writer = llm_pg.sessions()
    assert repo(writer).put(values("a" * 64), sources=[SOURCE], epochs={SOURCE: 0})  # not committed
    done = threading.Event()
    removed: list[int] = []

    def delete_source() -> None:
        with llm_pg.sessions() as session:
            removed.append(
                repo(session).retire_sources(PROJECT, SOURCE_DOCUMENT_VERSION, [SOURCE[1]])
            )
            session.commit()
        done.set()

    thread = threading.Thread(target=delete_source)
    thread.start()
    with llm_pg.engine.connect() as probe:  # the deletion is parked on the source's advisory lock
        for _ in range(200):
            waiting = probe.execute(
                text("SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND NOT granted")
            ).scalar()
            if waiting or done.is_set():
                break
            done.wait(0.025)
    assert waiting == 1 and not done.is_set()
    writer.commit()  # the answer becomes visible; only now can the deletion proceed
    writer.close()
    thread.join(10)
    assert done.is_set() and removed == [1]  # it saw the committed answer and removed it
    assert count(llm_pg) == 0


def test_lineage_pg02_a_deletion_that_committed_first_refuses_the_stale_writer(
    llm_pg: Db,
) -> None:
    with llm_pg.sessions() as session:
        stale = repo(session).epochs([SOURCE])
    with llm_pg.sessions() as session:
        repo(session).retire_sources(PROJECT, SOURCE_DOCUMENT_VERSION, [SOURCE[1]])
        session.commit()
    with llm_pg.sessions() as session:
        assert repo(session).put(values("b" * 64), sources=[SOURCE], epochs=stale) is False
        session.commit()
    assert count(llm_pg) == 0
    with llm_pg.sessions() as session:
        assert repo(session).put(
            values("b" * 64), sources=[SOURCE], epochs=repo(session).epochs([SOURCE])
        )
        session.commit()
    assert count(llm_pg) == 1


def test_lineage_pg03_racing_writers_and_deleters_never_leave_a_stale_answer(
    llm_pg: Db,
) -> None:
    """Every round: the writer read epoch 0, then a deletion commits concurrently. Whichever side
    wins the lock, no answer derived from the deleted source may remain."""
    for round_no in range(25):
        source = (SOURCE_DOCUMENT_VERSION, str(uuid.uuid4()))
        with llm_pg.sessions() as session:
            epochs = repo(session).epochs([source])
        start = threading.Barrier(2)
        errors: list[BaseException] = []

        def write(
            start: threading.Barrier = start,
            errors: list[BaseException] = errors,
            source: tuple[str, str] = source,
            epochs: dict[tuple[str, str], int] = epochs,
            n: int = round_no,
        ) -> None:
            try:
                start.wait(5)
                with llm_pg.sessions() as session:
                    repo(session).put(
                        values(f"{n:02d}".ljust(64, "w")), sources=[source], epochs=epochs
                    )
                    session.commit()
            except BaseException as exc:
                errors.append(exc)

        def delete(
            start: threading.Barrier = start,
            errors: list[BaseException] = errors,
            source: tuple[str, str] = source,
        ) -> None:
            try:
                start.wait(5)
                with llm_pg.sessions() as session:
                    repo(session).retire_sources(PROJECT, SOURCE_DOCUMENT_VERSION, [source[1]])
                    session.commit()
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=write), threading.Thread(target=delete)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(15)
        assert not errors, errors
    assert count(llm_pg) == 0  # 25 rounds, 25 deleted sources: nothing survives


def test_lineage_pg04_the_database_itself_enforces_scope_and_visibility(llm_pg: Db) -> None:
    def refused(tenant: uuid.UUID, **over: Any) -> bool:
        """`put` turns a constraint violation into False (nothing stored): the database said no."""
        with llm_pg.sessions() as session:
            stored = repo(session, tenant).put(values(**over))
            session.commit()
            return stored

    assert refused(OTHER, key="c" * 64, project_id=PROJECT) is False  # another tenant's project
    assert refused(TENANT, key="d" * 64, visibility="PRIVATE") is False  # PRIVATE needs an owner
    assert (
        refused(TENANT, key="e" * 64, visibility="PRIVATE", owner_user_id=uuid.uuid4()) is False
    )  # the owner is not a user of this tenant
    assert refused(TENANT, key="f" * 64, owner_user_id=uuid.uuid4()) is False  # PROJECT: no owner
    assert count(llm_pg) == 0
    assert refused(TENANT, key="1" * 64) is True  # and the legitimate shape is stored
    assert count(llm_pg) == 1


def test_lineage_pg05_epochs_are_per_tenant_and_retiring_is_tenant_scoped(llm_pg: Db) -> None:
    with llm_pg.sessions() as session:
        assert repo(session).put(values("g" * 64), sources=[SOURCE])
        session.commit()
    with llm_pg.sessions() as session:  # another tenant retiring the same source id removes nothing
        other = repo(session, OTHER)
        assert other.retire_sources(PROJECT_OTHER, SOURCE_DOCUMENT_VERSION, [SOURCE[1]]) == 0
        session.commit()
    assert count(llm_pg) == 1
    with llm_pg.sessions() as session:
        assert list(session.scalars(select(LlmSourceEpoch.tenant_id))) == [OTHER]
    with llm_pg.sessions() as session, pytest.raises(IntegrityError):  # cannot mint epochs on a
        repo(session, OTHER).retire_sources(
            PROJECT, SOURCE_DOCUMENT_VERSION, ["x"]
        )  # foreign project
        session.commit()
