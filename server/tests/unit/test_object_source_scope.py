"""Object-source anchors must prevent forged parent scope before adding object references."""

import uuid
from collections.abc import Iterator

import pytest
from sbam_api.artifacts.models import Artifact
from sbam_api.db.base import Base
from sbam_api.identity.models import Tenant
from sbam_api.ingest.models import Document, DocumentVersion
from sbam_api.projects.models import Project
from sbam_contracts.state_machines import DocumentVersionState, ProjectPipelineState
from sqlalchemy import Engine, UniqueConstraint, create_engine, event, insert, select
from sqlalchemy.exc import IntegrityError

A, B, PA, PB, QA, DA, DB = (uuid.uuid4() for _ in range(7))


@pytest.fixture
def database() -> Iterator[Engine]:
    engine = create_engine("sqlite://").execution_options(schema_translate_map={"sbam": None})

    @event.listens_for(engine, "connect")
    def keys(connection: object, _record: object) -> None:
        connection.execute("PRAGMA foreign_keys=ON")  # type: ignore[attr-defined]

    Base.metadata.create_all(
        engine,
        tables=[
            Base.metadata.tables["sbam." + model.__tablename__]
            for model in (Tenant, Project, Document, DocumentVersion, Artifact)
        ],
    )
    with engine.begin() as conn:
        conn.execute(insert(Tenant), [dict(id=t, name=str(t), row_version=1) for t in (A, B)])
        conn.execute(
            insert(Project),
            [
                dict(
                    id=p,
                    tenant_id=t,
                    name=str(p),
                    row_version=1,
                    state=next(iter(ProjectPipelineState)).value,
                )
                for t, p in ((A, PA), (B, PB), (A, QA))
            ],
        )
        conn.execute(
            insert(Document),
            [
                dict(id=i, tenant_id=t, project_id=p, title=str(i), row_version=1)
                for i, t, p in ((DA, A, PA), (DB, B, PB))
            ],
        )
    yield engine
    engine.dispose()


def artifact(tenant: uuid.UUID = A, project: uuid.UUID = PA) -> dict[str, object]:
    return dict(
        id=uuid.uuid4(),
        tenant_id=tenant,
        project_id=project,
        kind="EXPORT",
        storage_key=str(uuid.uuid4()),
        sha256="a" * 64,
        size=4,
        content_type="text/plain",
        row_version=1,
    )


def version(
    tenant: uuid.UUID = A, project: uuid.UUID = PA, document: uuid.UUID = DA
) -> dict[str, object]:
    return dict(
        id=uuid.uuid4(),
        tenant_id=tenant,
        project_id=project,
        document_id=document,
        state=next(iter(DocumentVersionState)).value,
        storage_key=str(uuid.uuid4()),
        sha256="a" * 64,
        size=4,
        mime="text/plain",
        row_version=1,
    )


@pytest.mark.parametrize("tenant,project", [(A, PB), (B, PA), (A, uuid.uuid4())])
def test_object_anchor_t01_foreign_or_missing_artifact_project_refuses(
    database: Engine, tenant: uuid.UUID, project: uuid.UUID
) -> None:
    with pytest.raises(IntegrityError), database.begin() as conn:
        conn.execute(insert(Artifact), artifact(tenant, project))


@pytest.mark.parametrize("tenant,project,document", [(A, PA, DB), (B, PB, DA), (A, QA, DA)])
def test_object_anchor_t02_document_version_parent_scope_refuses(
    database: Engine, tenant: uuid.UUID, project: uuid.UUID, document: uuid.UUID
) -> None:
    with pytest.raises(IntegrityError), database.begin() as conn:
        conn.execute(insert(DocumentVersion), version(tenant, project, document))


@pytest.mark.parametrize("project,parent", [(PA, DB), (QA, DA)])
def test_object_anchor_t03_document_parent_scope_refuses(
    database: Engine, project: uuid.UUID, parent: uuid.UUID
) -> None:
    with pytest.raises(IntegrityError), database.begin() as conn:
        conn.execute(
            insert(Document),
            dict(
                id=uuid.uuid4(),
                tenant_id=A,
                project_id=project,
                parent_document_id=parent,
                title="child",
                row_version=1,
            ),
        )


def test_object_anchor_t04_valid_anchors_keep_existing_identity_and_fields(
    database: Engine,
) -> None:
    a, v = artifact(), version()
    with database.begin() as conn:
        conn.execute(insert(Artifact), a)
        conn.execute(insert(DocumentVersion), v)
    with database.connect() as conn:
        assert conn.execute(select(Artifact.id, Artifact.tenant_id, Artifact.project_id)).one() == (
            a["id"],
            A,
            PA,
        )
        assert conn.execute(select(DocumentVersion.id, DocumentVersion.document_id)).one() == (
            v["id"],
            DA,
        )


def test_object_anchor_t05_scoped_candidate_keys_exist_without_new_tables() -> None:
    for model in (Artifact, Document, DocumentVersion):
        assert any(
            tuple(c.name for c in constraint.columns) == ("tenant_id", "project_id", "id")
            for constraint in Base.metadata.tables["sbam." + model.__tablename__].constraints
            if isinstance(constraint, UniqueConstraint)
        )
