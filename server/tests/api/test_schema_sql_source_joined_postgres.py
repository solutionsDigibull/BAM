# ruff: noqa: F811, F401, E501
"""Schema SQL source (`PUT W/schema-sql/source`) on the joined command (real PostgreSQL).

`service.set_source` reads the uploaded .sql (read-only storage access) and writes the schema version + the
SCHEMA_SQL_SOURCE_SET audit; the joined command commits them with the `<COMMAND>_COMMAND` audit, the lease and the
journal in ONE commit. A refused step (not a .sql, unparsable SQL, Workflow BUILDING) answers its precise error and
commits only the security journal. The same key replayed writes nothing a second time."""

import io
import uuid
from contextlib import contextmanager
from typing import Any

from joined_pg_harness import World, _gated, assert_command_evidence, joined, key, scalar, world
from sbam_api.ingest.models import Document, DocumentVersion
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_db_routing_on_postgres import TENANT_A
from test_isatvon_generate_joined_postgres import _seed

GOOD_SQL = b"CREATE TABLE accounts (id integer PRIMARY KEY, name text NOT NULL);\n"
BAD_SQL = b"CREATE TABLE ((( nope;\n"


class FakeStorage:
    """Just `open(key)`: the uploaded .sql by storage key."""

    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects

    @contextmanager
    def open(self, storage_key: str):  # type: ignore[no-untyped-def]
        yield io.BytesIO(self.objects[storage_key])


def _sql_doc(
    world: World, pid: str, content: bytes, *, detected: str = "sql"
) -> tuple[uuid.UUID, FakeStorage]:
    url = make_url(world.dsn).set(database=world.database, drivername="postgresql+psycopg")
    engine = create_engine(url.render_as_string(hide_password=False))
    storage_key = f"{TENANT_A}/{pid}/uploads/{uuid.uuid4().hex}"
    with Session(engine) as s:
        document = Document(tenant_id=TENANT_A, project_id=uuid.UUID(pid), title="schema.sql")
        s.add(document)
        s.flush()
        version = DocumentVersion(
            tenant_id=TENANT_A, project_id=uuid.UUID(pid), document_id=document.id, storage_key=storage_key,
            sha256="c" * 64, size=len(content), mime="application/sql", scan_status="CLEAN", detected_type=detected,
        )  # fmt: skip
        version.state = "PARSED"
        s.add(version)
        s.commit()
        out = document.id
    engine.dispose()
    return out, FakeStorage({storage_key: content})


def _put(world: World, token: str, pid: str, wf: uuid.UUID, doc: uuid.UUID, k: str):  # type: ignore[no-untyped-def]
    return _gated(
        world,
        "PUT",
        f"/projects/{pid}/workflows/{wf}/schema-sql/source",
        token,
        json={"document_id": str(doc)},
        headers={"Idempotency-Key": k},
    )


def _versions(world: World, wf: uuid.UUID) -> int:
    return int(
        scalar(world, "SELECT count(*) FROM sbam.workflow_schemas WHERE workflow_id=%s", (str(wf),))
    )


def _audits(world: World, wf: uuid.UUID) -> int:
    return int(
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SCHEMA_SQL_SOURCE_SET' AND entity_id=%s",
            (str(wf),),
        )
    )


def test_ss01_set_source_commits_version_audit_lease_and_journal_together(world: World) -> None:
    _fde, pid, token, wf, _subs = _seed(world, "Ss01")
    doc, storage = _sql_doc(world, pid, GOOD_SQL)
    world.gated_app.state.storage = storage
    with joined(world):
        k = key("op-ss01")
        res = _put(world, token, pid, wf, doc, k)
        assert res.status_code == 200, res.text
    assert res.json()["tables"] == ["accounts"]
    assert _versions(world, wf) == 1
    assert _audits(world, wf) == 1
    assert_command_evidence(world, "schema_sql_source_set", k)


def test_ss02_same_key_replayed_writes_nothing_a_second_time(world: World) -> None:
    _fde, pid, token, wf, _subs = _seed(world, "Ss02")
    doc, storage = _sql_doc(world, pid, GOOD_SQL)
    world.gated_app.state.storage = storage
    with joined(world):
        k = key("op-ss02")
        assert _put(world, token, pid, wf, doc, k).status_code == 200
        again = _put(world, token, pid, wf, doc, k)
        assert again.status_code == 409, again.text
    assert _versions(world, wf) == 1
    assert _audits(world, wf) == 1


def test_ss03_unparsable_sql_is_422_and_commits_only_the_journal(world: World) -> None:
    _fde, pid, token, wf, _subs = _seed(world, "Ss03")
    doc, storage = _sql_doc(world, pid, BAD_SQL)
    world.gated_app.state.storage = storage
    with joined(world):
        k = key("op-ss03")
        res = _put(world, token, pid, wf, doc, k)
        assert res.status_code == 422, res.text
    assert _versions(world, wf) == 0
    assert _audits(world, wf) == 0
    assert_command_evidence(world, "schema_sql_source_set", k)


def test_ss04_a_document_that_is_not_sql_is_refused_and_commits_only_the_journal(
    world: World,
) -> None:
    _fde, pid, token, wf, _subs = _seed(world, "Ss04")
    doc, storage = _sql_doc(world, pid, GOOD_SQL, detected="pdf")
    world.gated_app.state.storage = storage
    with joined(world):
        k = key("op-ss04")
        res = _put(world, token, pid, wf, doc, k)
        assert res.status_code in (415, 422), res.text
    assert _versions(world, wf) == 0
    assert_command_evidence(world, "schema_sql_source_set", k)


def test_ss05_a_building_workflow_is_409_and_commits_only_the_journal(world: World) -> None:
    _fde, pid, token, wf, _subs = _seed(world, "Ss05", wf_state="BUILDING")
    doc, storage = _sql_doc(world, pid, GOOD_SQL)
    world.gated_app.state.storage = storage
    with joined(world):
        k = key("op-ss05")
        res = _put(world, token, pid, wf, doc, k)
        assert res.status_code == 409, res.text
        assert res.json()["code"] == "WORKFLOW_BUILDING"
    assert _versions(world, wf) == 0
    assert_command_evidence(world, "schema_sql_source_set", k)
