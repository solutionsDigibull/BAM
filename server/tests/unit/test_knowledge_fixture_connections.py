"""#1360: actual concurrent connection ownership and transaction visibility, without sleeps."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from typing import cast

import pytest
from knowledge_db import World, add_project, knowledge_sessions
from sbam_api.projects.models import Project
from sqlalchemy import Engine, literal, select
from sqlalchemy.orm import Session, sessionmaker


def engine_of(sessions: sessionmaker[Session]) -> Engine:
    return cast(Engine, sessions.kw["bind"])


def overlap(sessions: sessionmaker[Session]) -> tuple[object, object]:
    """Both threads own checked-out connections until both queries have completed."""
    barrier, first_query = Barrier(2), Event()

    def worker(first: bool) -> object:
        with sessions() as session:
            physical = session.connection().connection.driver_connection
            assert physical is not None
            barrier.wait(timeout=5)
            if not first:
                assert first_query.wait(timeout=5)
            assert session.scalar(select(literal(1360))) == 1360
            if first:
                first_query.set()
            barrier.wait(timeout=5)
            return physical

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(worker, first) for first in (True, False)]
        try:
            return futures[0].result(timeout=15), futures[1].result(timeout=15)
        finally:
            first_query.set()
            barrier.abort()


def visibility(sessions: sessionmaker[Session], project_id: object) -> str:
    """Read while a different session holds a flushed, uncommitted project update."""
    written, read = Event(), Event()

    def writer() -> None:
        try:
            with sessions() as session:
                project = session.get(Project, project_id)
                assert project is not None
                project.name = "uncommitted-fixture"
                session.flush()
                written.set()
                assert read.wait(timeout=5)
                session.rollback()
        finally:
            written.set()

    def reader() -> str:
        try:
            assert written.wait(timeout=5)
            with sessions() as session:
                name = session.scalar(select(Project.name).where(Project.id == project_id))
                assert name is not None
                return name
        finally:
            read.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        writer_future, reader_future = executor.submit(writer), executor.submit(reader)
        try:
            name = reader_future.result(timeout=15)
            writer_future.result(timeout=15)
            return name
        finally:
            read.set()


def test_fixturedb_t01_static_pool_shares_a_physical_connection() -> None:
    sessions = knowledge_sessions()
    try:
        first, second = overlap(sessions)
        assert first is second  # deterministic unsafe control, not a timing-dependent exception
    finally:
        engine_of(sessions).dispose()


@pytest.mark.parametrize("mode", ["default", "legacy-false", "legacy-true"])
def test_fixturedb_t02_world_background_work_gets_independent_connections(
    tmp_path: Path, mode: str
) -> None:
    world = World(tmp_path) if mode == "default" else World(tmp_path, mode == "legacy-true")
    try:
        first, second = overlap(world.sessions)
        assert first is not second
    finally:
        engine_of(world.sessions).dispose()


@pytest.mark.parametrize("file_backed", [False, True], ids=["unsafe-control", "file-backed"])
def test_fixturedb_t01_t02_uncommitted_changes_do_not_cross_connections(
    tmp_path: Path, file_backed: bool
) -> None:
    sessions = knowledge_sessions(tmp_path / "transactions.sqlite" if file_backed else None)
    try:
        # Use the same real schema and seed path as World, keeping the comparison controlled.
        project_id = add_project(sessions)
        with sessions() as session:
            original = session.scalar(select(Project.name).where(Project.id == project_id))
        observed = visibility(sessions, project_id)
        assert observed == (original if file_backed else "uncommitted-fixture")
        with sessions() as session:
            assert session.scalar(select(Project.name).where(Project.id == project_id)) == original
    finally:
        engine_of(sessions).dispose()


def test_fixturedb_t03_same_storage_root_still_has_fresh_databases(tmp_path: Path) -> None:
    root = tmp_path / "nested" / "world"
    worlds: list[World] = []
    try:
        for _ in range(2):
            worlds.append(World(root))
        first, second = worlds
        with second.sessions() as session:
            assert session.get(Project, first.project) is None
            assert session.get(Project, second.project) is not None
        databases = [engine_of(world.sessions).url.database for world in worlds]
        assert all(database and Path(database).is_relative_to(root) for database in databases)
        assert databases[0] != databases[1]
    finally:
        for world in worlds:
            engine_of(world.sessions).dispose()


def test_fixturedb_t03_worker_connections_close_on_session_return(tmp_path: Path) -> None:
    world = World(tmp_path)
    try:
        for physical in overlap(world.sessions):
            assert isinstance(physical, sqlite3.Connection)
            with pytest.raises(sqlite3.ProgrammingError):
                physical.execute("select 1")
    finally:
        engine_of(world.sessions).dispose()
