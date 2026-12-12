# ruff: noqa: E501
"""C4b: `embedding_cache` is scoped by the authority that produced a vector (project, visibility, owner), retired by
source version, and a late writer can never publish a vector of a deleted document."""

import uuid

import pytest
from knowledge_db import TENANT, World, add_document, add_project
from sbam_api.db.repository import TenantContext
from sbam_api.ingest.models import DocumentVersion
from sbam_api.llm.models import EmbeddingCacheEntry
from sbam_api.llm.repository import EmbeddingCacheRepository
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

pytest_plugins = ()
VEC = b"\x00\x00\x80\x3f" * 4


@pytest.fixture
def w(tmp_path):  # type: ignore[no-untyped-def]
    world = World(tmp_path)
    EmbeddingCacheEntry.__table__.create(world.sessions.kw["bind"], checkfirst=True)  # type: ignore[attr-defined]
    return world


def user(w) -> uuid.UUID:  # type: ignore[no-untyped-def]
    from sbam_api.identity.models import User

    with w.sessions() as s:
        row = User(
            tenant_id=TENANT,
            keycloak_sub=f"sub-{uuid.uuid4()}",
            portal_roles=["sbam-fde"],
            status="ACTIVE",
        )
        s.add(row)
        s.commit()
        return row.id


def repo(session, project, tenant=TENANT):  # type: ignore[no-untyped-def]
    return EmbeddingCacheRepository(session, TenantContext(tenant, project))


def rows(w) -> int:  # type: ignore[no-untyped-def]
    with w.sessions() as s:
        return int(s.scalar(select(func.count()).select_from(EmbeddingCacheEntry)) or 0)


def test_ec01_a_vector_is_served_to_its_own_project_only(w) -> None:  # type: ignore[no-untyped-def]
    other = add_project(w.sessions)
    with w.sessions() as s:
        repo(s, w.project).put_many([("aa", VEC)], "m", 4, None)
        s.commit()
    with w.sessions() as s:
        assert repo(s, w.project).vectors(["aa"], "m", 4) == {"aa": VEC}
        assert (
            repo(s, other).vectors(["aa"], "m", 4) == {}
        )  # same tenant, same text, another project
        assert repo(s, w.project, uuid.uuid4()).vectors(["aa"], "m", 4) == {}  # another tenant
    with w.sessions() as s:  # the other project stores its own; neither overwrites the other
        repo(s, other).put_many([("aa", VEC + VEC)], "m", 4, None)
        s.commit()
    with w.sessions() as s:
        assert repo(s, w.project).vectors(["aa"], "m", 4) == {"aa": VEC}
        assert repo(s, other).vectors(["aa"], "m", 4) == {"aa": VEC + VEC}


def test_ec02_a_private_vector_is_served_to_its_owner_only(w) -> None:  # type: ignore[no-untyped-def]
    owner, stranger = user(w), user(w)
    with w.sessions() as s:
        repo(s, w.project).put_many([("bb", VEC)], "m", 4, None, owner_user_id=owner)
        s.commit()
    with w.sessions() as s:
        r = repo(s, w.project)
        assert r.vectors(["bb"], "m", 4, owner_user_id=owner) == {"bb": VEC}
        assert r.vectors(["bb"], "m", 4, owner_user_id=stranger) == {}
        assert r.vectors(["bb"], "m", 4) == {}  # the project-wide read never sees a private vector
        assert r.purge_owner(stranger) == 0 and r.purge_owner(owner) == 1
        s.commit()
    assert rows(w) == 0


def test_ec03_the_database_refuses_a_private_row_without_an_owner_and_the_reverse(w) -> None:  # type: ignore[no-untyped-def]
    for visibility, owner in (("PRIVATE", None), ("PROJECT", uuid.uuid4())):
        with w.sessions() as s:
            s.add(
                EmbeddingCacheEntry(
                    tenant_id=TENANT,
                    project_id=w.project,
                    text_sha256="cc",
                    model="m",
                    dims=4,
                    vector=VEC,
                    visibility=visibility,
                    owner_user_id=owner,
                    row_version=1,
                )
            )
            with pytest.raises(IntegrityError):
                s.commit()


def test_ec04_a_late_writer_cannot_publish_a_vector_of_a_deleted_version(w) -> None:  # type: ignore[no-untyped-def]
    version_id = add_document(w.sessions, w.storage, w.project, "text")  # a parsed, live version
    with w.sessions() as s:
        repo(s, w.project).put_many([("dd", VEC)], "m", 4, version_id)
        s.commit()
    assert rows(w) == 1
    with (
        w.sessions() as s
    ):  # the delete: state flips, and the version's vectors are retired in the same transaction
        s.get(DocumentVersion, version_id).state = "DELETED"  # type: ignore[union-attr]
        assert repo(s, w.project).purge_versions([version_id]) == 1
        s.commit()
    with w.sessions() as s:  # a writer that began before the delete now stores nothing
        repo(s, w.project).put_many([("ee", VEC)], "m", 4, version_id)
        s.commit()
    assert rows(w) == 0
    for state in ("PURGED",):
        with w.sessions() as s:
            s.get(DocumentVersion, version_id).state = state  # type: ignore[union-attr]
            repo(s, w.project).put_many([("ff", VEC)], "m", 4, version_id)
            s.commit()
    assert rows(w) == 0


def test_ec05_a_foreign_version_id_is_never_a_live_source(w) -> None:  # type: ignore[no-untyped-def]
    other = add_project(w.sessions)
    foreign = add_document(w.sessions, w.storage, other, "text")
    with w.sessions() as s:
        repo(s, w.project).put_many([("gg", VEC)], "m", 4, foreign)  # version of another project
        s.commit()
    assert rows(w) == 0


def test_ec06_purge_project_removes_exactly_that_projects_vectors(w) -> None:  # type: ignore[no-untyped-def]
    other = add_project(w.sessions)
    with w.sessions() as s:
        repo(s, w.project).put_many([("a1", VEC), ("a2", VEC)], "m", 4, None)
        repo(s, other).put_many([("a1", VEC)], "m", 4, None)
        s.commit()
    with w.sessions() as s:
        assert repo(s, w.project).purge_project() == 2
        s.commit()
    assert rows(w) == 1
    with w.sessions() as s:
        assert repo(s, other).vectors(["a1"], "m", 4) == {"a1": VEC}


def test_ec07_the_cache_needs_a_project(w) -> None:  # type: ignore[no-untyped-def]
    with w.sessions() as s:
        with pytest.raises(ValueError):
            repo(s, None).vectors(["x"], "m", 4)
