"""Audit R14: a retried keyed platform audit event is one row, not two (real PostgreSQL)."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

DSN = os.environ.get("SCHEMA_CHECK_TEST_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="needs SCHEMA_CHECK_TEST_DSN (owned PostgreSQL)")
SERVER = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    name = f"audit_idem_{uuid.uuid4().hex[:8]}"
    admin = create_engine(
        DSN.replace("postgresql://", "postgresql+psycopg://"), isolation_level="AUTOCOMMIT"
    )
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    url = DSN.replace("postgresql://", "postgresql+psycopg://").replace("/postgres?", f"/{name}?")
    env = {**os.environ, "DATABASE_URL": url.replace("+psycopg", ""), "PYTHONPATH": "api:contracts"}
    subprocess.run(
        [sys.executable, "-m", "sbam_api.db.migrate", "upgrade", "head"],
        cwd=SERVER,
        env=env,
        check=True,
        capture_output=True,
    )
    eng = create_engine(url)
    yield eng
    eng.dispose()
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))


def _insert(engine: Engine, tenant: uuid.UUID | None, key: str | None, entity: str = "e1") -> None:
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO sbam.audit_log (id, tenant_id, actor_id, action, entity_type,"
                " entity_id, correlation_id, idempotency_key)"
                " VALUES (:id, :t, 'SYSTEM', 'x', 'sys', :e, 'c', :k)"
            ),
            {"id": uuid.uuid4(), "t": tenant, "e": entity, "k": key},
        )


def test_a_repeated_keyed_platform_event_is_refused(engine: Engine) -> None:
    _insert(engine, None, "k-1")
    with pytest.raises(IntegrityError):
        _insert(engine, None, "k-1")


def test_different_keys_entities_and_unkeyed_rows_still_insert(engine: Engine) -> None:
    _insert(engine, None, "k-2")
    _insert(engine, None, "k-3")
    _insert(engine, None, "k-2", entity="other")
    _insert(engine, None, None)
    _insert(engine, None, None)  # unkeyed platform events stay unconstrained


def test_the_tenant_constraint_is_unchanged(engine: Engine) -> None:
    tenant = uuid.uuid4()
    _insert(engine, tenant, "t-1")
    with pytest.raises(IntegrityError):
        _insert(engine, tenant, "t-1")
    _insert(engine, uuid.uuid4(), "t-1")  # another tenant may use the same key
