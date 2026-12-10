"""Derived-data authority lineage for LLM answers: scope-bound keys, narrow source deletion and the
stale-publication fence. SQLite with the real tables; the lock race is in the PostgreSQL twin."""

import asyncio
import json
import uuid
from typing import Any

import pytest
from llm_db import PROJECT, TENANT, FakeBifrost, completion, make_client, scope
from pydantic import BaseModel, ConfigDict
from sbam_api.db.repository import TenantContext
from sbam_api.llm.models import (
    SOURCE_DOCUMENT_VERSION,
    SOURCE_PROJECT_DOCUMENTS,
    LlmDerivative,
    LlmDerivativeSource,
    LlmSourceEpoch,
)
from sbam_api.llm.repository import LlmDerivativeRepository
from sbam_workers.llm.client import cache_key
from sbam_workers.llm.store import LlmScope
from sqlalchemy import select

GOOD = json.dumps({"count": 3, "label": "ok"})
V1, V2 = str(uuid.uuid4()), str(uuid.uuid4())


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    count: int
    label: str


def ask(client: Any, sc: LlmScope, context: dict[str, str] | None = None) -> Any:
    return asyncio.run(
        client.run(
            alias="sbam-sow",
            prompt_id="smoke",
            output_type=Answer,
            context=context or {"rfq": "Quote 12 cables"},
            scope=sc,
        )
    )


def reply() -> dict[str, Any]:
    return completion(GOOD, cost={"total_cost": 0.5})


def sc(**over: Any) -> LlmScope:
    return scope(**over)


# --- the key binds the authority ---------------------------------------------------------------


def test_the_key_binds_tenant_project_visibility_and_owner() -> None:
    msgs: Any = [{"role": "user", "content": "same bytes"}]
    base = cache_key("a", msgs, sc())
    assert base == cache_key("a", msgs, sc(attempt=9, correlation_id="other"))  # ids never enter
    assert base != cache_key("a", msgs, sc(project_id=uuid.uuid4()))
    assert base != cache_key("a", msgs, sc(tenant_id=uuid.uuid4()))
    owner_a, owner_b = uuid.uuid4(), uuid.uuid4()
    mine = cache_key("a", msgs, sc(visibility="PRIVATE", owner_user_id=owner_a))
    assert mine != base
    assert mine != cache_key("a", msgs, sc(visibility="PRIVATE", owner_user_id=owner_b))
    assert cache_key("a", msgs) != base  # the bare content hash is not any scope's key


def test_a_private_answer_is_never_served_to_another_user_or_to_the_project() -> None:
    bifrost = FakeBifrost([reply(), reply(), reply()])
    client, _ = make_client(bifrost)
    owner, other = uuid.uuid4(), uuid.uuid4()
    first = ask(client, sc(visibility="PRIVATE", owner_user_id=owner))
    again = ask(client, sc(visibility="PRIVATE", owner_user_id=owner, attempt=2))
    assert again.cached and len(bifrost.requests) == 1  # the owner's own repeat is a hit
    assert not ask(client, sc(visibility="PRIVATE", owner_user_id=other)).cached
    assert not ask(client, sc()).cached  # the shared project scope cannot read a private answer
    assert first.output == again.output and len(bifrost.requests) == 3


# --- lineage and narrow deletion ---------------------------------------------------------------


def repo_for(sessions: Any) -> Any:
    session = sessions()
    return session, LlmDerivativeRepository(session, TenantContext(TENANT, None))


def test_a_declared_source_is_recorded_and_undeclared_depends_on_project_documents() -> None:
    bifrost = FakeBifrost([reply(), reply()])
    client, sessions = make_client(bifrost)
    ask(client, sc(sources=((SOURCE_DOCUMENT_VERSION, V1),)), {"rfq": "doc one"})
    ask(client, sc(), {"rfq": "no declared source"})
    with sessions() as session:
        kinds = {(r.source_kind, r.source_id) for r in session.scalars(select(LlmDerivativeSource))}
    assert kinds == {(SOURCE_DOCUMENT_VERSION, V1), (SOURCE_PROJECT_DOCUMENTS, str(PROJECT))}


def test_retiring_one_source_deletes_exactly_its_answers() -> None:
    bifrost = FakeBifrost([reply(), reply(), reply()])
    client, sessions = make_client(bifrost)
    ask(client, sc(sources=((SOURCE_DOCUMENT_VERSION, V1),)), {"rfq": "one"})
    ask(client, sc(sources=((SOURCE_DOCUMENT_VERSION, V2),)), {"rfq": "two"})
    ask(client, sc(), {"rfq": "undeclared"})
    session, repo = repo_for(sessions)
    with session:
        assert repo.retire_sources(PROJECT, SOURCE_DOCUMENT_VERSION, [V1]) == 1
        session.commit()
        left = {r.alias + str(r.id) for r in session.scalars(select(LlmDerivative))}
        assert len(left) == 2  # the other document's answer and the undeclared one survive
        assert repo.retire_sources(PROJECT, SOURCE_PROJECT_DOCUMENTS, [str(PROJECT)]) == 1
        session.commit()
        sources = {r.source_id for r in session.scalars(select(LlmDerivativeSource))}
    assert sources == {V2}  # lineage rows went with their answers


def test_retiring_a_source_of_another_tenant_or_project_deletes_nothing() -> None:
    bifrost = FakeBifrost([reply()])
    client, sessions = make_client(bifrost)
    ask(client, sc(sources=((SOURCE_DOCUMENT_VERSION, V1),)))
    with sessions() as session:
        other_tenant = LlmDerivativeRepository(session, TenantContext(uuid.uuid4(), None))
        assert other_tenant.retire_sources(PROJECT, SOURCE_DOCUMENT_VERSION, [V1]) == 0
        other_project = LlmDerivativeRepository(session, TenantContext(TENANT, None))
        assert other_project.retire_sources(uuid.uuid4(), SOURCE_DOCUMENT_VERSION, [V1]) == 0
        session.commit()
        assert session.scalars(select(LlmDerivative)).all()


# --- the publication fence ---------------------------------------------------------------------


def test_an_answer_computed_before_its_source_was_deleted_is_not_published() -> None:
    bifrost = FakeBifrost([reply()])
    client, sessions = make_client(bifrost)
    declared = ((SOURCE_DOCUMENT_VERSION, V1),)
    store = client.store
    stale = store.source_epochs(sc(sources=declared))  # read before "asking the model"
    session, repo = repo_for(sessions)
    with session:
        repo.retire_sources(PROJECT, SOURCE_DOCUMENT_VERSION, [V1])  # the document is deleted
        session.commit()
    values = {
        "cache_key": "k" * 64,
        "alias": "sbam-sow",
        "prompt_id": "smoke",
        "prompt_version": "1",
        "output": {"count": 1, "label": "x"},
    }
    assert store.put_derivative(sc(sources=declared), values, epochs=stale) is False
    fresh = store.source_epochs(sc(sources=declared))
    assert fresh != stale
    assert store.put_derivative(sc(sources=declared), values, epochs=fresh) is True
    with sessions() as s:
        assert s.scalars(select(LlmSourceEpoch.epoch)).one() == 1
        assert s.scalars(select(LlmDerivative)).one().project_id == PROJECT


def test_the_client_does_not_publish_when_the_source_changes_during_the_call() -> None:
    declared = ((SOURCE_DOCUMENT_VERSION, V1),)
    holder: dict[str, Any] = {}

    class Racing(FakeBifrost):
        """The document is deleted while the model is still answering."""

        def __call__(self, request: Any) -> Any:
            session, repo = repo_for(holder["sessions"])
            with session:
                repo.retire_sources(PROJECT, SOURCE_DOCUMENT_VERSION, [V1])
                session.commit()
            return super().__call__(request)

    bifrost = Racing([reply()])
    client, sessions = make_client(bifrost)
    holder["sessions"] = sessions
    result = ask(client, sc(sources=declared))
    assert result.output.count == 3  # the caller still gets its answer for this one request
    with sessions() as s:
        assert s.scalars(select(LlmDerivative)).all() == []  # but nothing stale is cached


@pytest.mark.parametrize("visibility,owner", [("PROJECT", uuid.uuid4()), ("PRIVATE", None)])
def test_visibility_and_owner_must_agree(visibility: str, owner: uuid.UUID | None) -> None:
    from sqlalchemy.exc import IntegrityError

    _, sessions = make_client(FakeBifrost([]))
    with sessions() as session, pytest.raises(IntegrityError):
        session.add(
            LlmDerivative(
                tenant_id=TENANT,
                project_id=PROJECT,
                cache_key="z" * 64,
                visibility=visibility,
                owner_user_id=owner,
                alias="a",
                prompt_id="p",
                prompt_version="1",
                output={},
                row_version=1,
            )
        )
        session.commit()
