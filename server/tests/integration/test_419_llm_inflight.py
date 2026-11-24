"""#419: concurrent identical LLM calls ask the model once, on a real PostgreSQL.

N identical `run()` calls start together against a transport that counts posts and takes a
second: one holds the key and calls, the rest wait for its answer and are served as cache hits.
Each test gets a scratch database (migrated to head) on the Compose stack's PostgreSQL, or on the
one `SCHEMA_CHECK_TEST_DSN` names, and drops it afterwards. The mock LLM only: no real model.
"""

import asyncio
import json
import os
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import psycopg
import pytest
from alembic import command
from llm_db import FakeBifrost, completion, make_client, scope
from pydantic import BaseModel, ConfigDict
from sbam_api.db.migrate import config
from sbam_api.db.repository import TenantContext
from sbam_api.db.session import make_engine
from sbam_api.llm.models import LlmCall, LlmDerivative, LlmInflight
from sbam_api.llm.repository import LlmInflightRepository
from sbam_workers.llm.client import LlmClient
from sqlalchemy import func, pool, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from .conftest import is_open, port
from .test_profiles import env_value

pytestmark = pytest.mark.integration

GOOD = json.dumps({"count": 3, "label": "ok"})


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    count: int
    label: str


class SlowBifrost(FakeBifrost):
    """The fake Bifrost, but each request takes `delay` seconds, so callers overlap."""

    def __init__(self, replies: list[Any], delay: float = 1.0) -> None:
        super().__init__(replies)
        self.delay = delay

    async def __call__(self, request: httpx.Request) -> httpx.Response:  # type: ignore[override]
        await asyncio.sleep(self.delay)
        return super().__call__(request)


def _dsn() -> str:
    explicit = os.environ.get("SCHEMA_CHECK_TEST_DSN")
    if explicit:
        return explicit
    if not is_open(port("POSTGRES_PORT", 5432)):
        pytest.skip("no PostgreSQL: set SCHEMA_CHECK_TEST_DSN or run `make up`")
    password = env_value("POSTGRES_PASSWORD")
    return f"postgresql://postgres:{password}@127.0.0.1:{port('POSTGRES_PORT', 5432)}/postgres"


class Db:
    def __init__(self, dsn: str) -> None:
        self.admin, self.name = dsn, f"t419_{uuid.uuid4().hex[:12]}"
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(f'CREATE DATABASE "{self.name}"')
        url = make_url(dsn.replace("postgresql://", "postgresql+psycopg://", 1))
        self.url = url.set(database=self.name).render_as_string(hide_password=False)
        before = os.environ.get("DATABASE_URL")  # alembic's env.py reads it; leave no trace
        os.environ["DATABASE_URL"] = self.url
        try:
            command.upgrade(config(), "head")
        finally:
            if before is None:
                del os.environ["DATABASE_URL"]
            else:
                os.environ["DATABASE_URL"] = before
        self.engine = make_engine(self.url, poolclass=pool.NullPool)
        self.sessions: sessionmaker[Session] = sessionmaker(self.engine, expire_on_commit=False)

    def count(self, model: Any) -> int:
        with self.sessions() as session:
            return int(session.scalar(select(func.count()).select_from(model)) or 0)

    def close(self) -> None:
        self.engine.dispose()
        with psycopg.connect(self.admin, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')


@pytest.fixture
def db() -> Iterator[Db]:
    database = Db(_dsn())
    yield database
    database.close()


def client_for(db: Db, bifrost: FakeBifrost, **over: Any) -> LlmClient:
    client, _ = make_client(bifrost, sessions=db.sessions, llm_inflight_poll_seconds=0.1, **over)
    return client


async def ask(client: LlmClient, sc: Any) -> Any:
    return await client.run(
        alias="sbam-sow",
        prompt_id="smoke",
        output_type=Answer,
        context={"rfq": "Quote 12 cables"},
        scope=sc,
    )


async def burst(client: LlmClient, n: int, **over: Any) -> list[Any]:
    return await asyncio.gather(
        *(ask(client, scope(**over)) for _ in range(n)), return_exceptions=True
    )


def test_419_ten_identical_calls_ask_the_model_once(db: Db) -> None:
    bifrost = SlowBifrost([completion(GOOD)])
    results = asyncio.run(burst(client_for(db, bifrost), 10))
    assert len(bifrost.requests) == 1  # exactly one post
    assert all(not isinstance(r, BaseException) for r in results), results
    assert {r.output.model_dump_json() for r in results} == {
        Answer(count=3, label="ok").model_dump_json()
    }
    assert sum(1 for r in results if r.cached) == 9
    assert db.count(LlmDerivative) == 1 and db.count(LlmInflight) == 0  # the hold is released
    with db.sessions() as session:  # 1 real call row + 9 provenance rows of the hits
        models = list(session.scalars(select(LlmCall.model)))
    assert len(models) == 10 and models.count("derivative-cache") == 9


def test_419_a_holder_that_died_is_replaced_by_one_waiter(db: Db) -> None:
    first = SlowBifrost([completion(GOOD)], delay=0)
    asyncio.run(burst(client_for(db, first), 1))  # learn the key, then undo the answer
    with db.sessions() as session:
        key = session.scalars(select(LlmDerivative.cache_key)).one()
        session.query(LlmDerivative).delete()
        session.commit()
        repo = LlmInflightRepository(session, TenantContext(scope().tenant_id, None))
        assert repo.claim(key, "killed-worker", -1) is True  # a holder whose lease already ran out
        session.commit()
    bifrost = SlowBifrost([completion(GOOD)])
    results = asyncio.run(burst(client_for(db, bifrost), 6))
    assert len(bifrost.requests) == 1  # one waiter took over and called; the rest were served
    assert all(not isinstance(r, BaseException) for r in results), results
    assert sum(1 for r in results if r.cached) == 5
    assert db.count(LlmInflight) == 0


def test_419_a_failed_holder_releases_the_key_and_nothing_failed_is_cached(db: Db) -> None:
    bifrost = SlowBifrost([httpx.ConnectError("down"), completion(GOOD)], delay=0.5)
    client = client_for(db, bifrost, llm_transport_attempts=1)
    results = asyncio.run(burst(client, 4))
    failures = [r for r in results if isinstance(r, BaseException)]
    done = [r for r in results if not isinstance(r, BaseException)]
    assert len(failures) == 1 and len(done) == 3  # the holder failed; a waiter took over
    assert len(bifrost.requests) == 2  # the failed post, then one retry by a waiter
    assert sum(1 for r in done if r.cached) == 2
    assert db.count(LlmDerivative) == 1  # only the good answer is cached
    assert db.count(LlmInflight) == 0
