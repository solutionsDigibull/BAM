"""#419: the lease on a cache key: one winner, a live lease holds, an expired one is taken over.

The repository's state machine on SQLite (the same statements run on PostgreSQL, where the
integration test covers real concurrency).
"""

import uuid

from llm_db import TENANT, llm_sessions
from sbam_api.db.repository import TenantContext
from sbam_api.llm.models import LlmInflight
from sbam_api.llm.repository import LlmInflightRepository
from sqlalchemy import select
from sqlalchemy.orm import Session

KEY = "a" * 64


def repo(session: Session, tenant: uuid.UUID = TENANT) -> LlmInflightRepository:
    return LlmInflightRepository(session, TenantContext(tenant, None))


def holders(session: Session, tenant: uuid.UUID = TENANT) -> list[str]:
    query = select(LlmInflight.owner).where(LlmInflight.tenant_id == tenant)
    return list(session.scalars(query))


def test_419_a_key_is_claimed_once() -> None:
    sessions = llm_sessions()
    with sessions() as session:
        assert repo(session).claim(KEY, "first", 300) is True
        session.commit()
    with sessions() as session:
        assert repo(session).claim(KEY, "second", 300) is False  # a live lease holds
        session.commit()
        assert holders(session) == ["first"]


def test_419_an_expired_lease_is_taken_over() -> None:
    sessions = llm_sessions()
    with sessions() as session:
        assert repo(session).claim(KEY, "dead", -1) is True  # already expired
        session.commit()
    with sessions() as session:
        assert repo(session).claim(KEY, "heir", 300) is True
        session.commit()
        assert holders(session) == ["heir"]
    with sessions() as session:
        assert repo(session).claim(KEY, "late", 300) is False  # the heir's lease is live


def test_419_release_by_a_non_owner_does_nothing_and_by_the_owner_frees_the_key() -> None:
    sessions = llm_sessions()
    with sessions() as session:
        repo(session).claim(KEY, "owner", 300)
        repo(session).release(KEY, "stranger")
        session.commit()
        assert holders(session) == ["owner"]
        repo(session).release(KEY, "owner")
        session.commit()
        assert holders(session) == []
        assert repo(session).claim(KEY, "next", 300) is True


def test_419_extend_only_works_for_the_owner() -> None:
    sessions = llm_sessions()
    with sessions() as session:
        repo(session).claim(KEY, "owner", -1)  # expired
        assert repo(session).extend(KEY, "stranger", 300) is False
        assert repo(session).extend(KEY, "owner", 300) is True  # now live again
        session.commit()
    with sessions() as session:
        assert repo(session).claim(KEY, "other", 300) is False


def test_419_the_hold_is_per_tenant() -> None:
    sessions = llm_sessions()
    with sessions() as session:
        assert repo(session).claim(KEY, "a", 300) is True
        assert repo(session, uuid.uuid4()).claim(KEY, "b", 300) is True  # another tenant, same key
