"""DB02 metadata compatibility and enforced relationships; PostgreSQL tests live separately."""

import uuid
from collections.abc import Iterator

import pytest
from sbam_api.db.base import Base
from sbam_api.identity.models import Tenant, User
from sbam_api.projects.models import Project, ProjectMember
from sbam_contracts.state_machines import ProjectPipelineState
from sqlalchemy import Engine, create_engine, delete, event, insert, select, update
from sqlalchemy.exc import IntegrityError

A, B, PA, PB, UA, UB, MEMBER = (uuid.uuid4() for _ in range(7))


@pytest.fixture
def database() -> Iterator[Engine]:
    engine = create_engine("sqlite://").execution_options(schema_translate_map={"sbam": None})

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection: object, _record: object) -> None:
        connection.execute("PRAGMA foreign_keys=ON")  # type: ignore[attr-defined]

    Base.metadata.create_all(
        engine,
        tables=[
            Base.metadata.tables["sbam." + name]
            for name in ("tenants", "users", "projects", "project_members")
        ],
    )
    with engine.begin() as conn:
        conn.execute(insert(Tenant), [dict(id=t, name=str(t), row_version=1) for t in (A, B)])
        conn.execute(
            insert(User),
            [
                dict(id=u, tenant_id=t, keycloak_sub=str(u), row_version=1)
                for t, u in ((A, UA), (B, UB))
            ],
        )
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
                for t, p in ((A, PA), (B, PB))
            ],
        )
    yield engine
    engine.dispose()


def member(project: uuid.UUID = PA, user: uuid.UUID = UA) -> dict[str, object]:
    return dict(id=MEMBER, tenant_id=A, project_id=project, user_id=user, row_version=1)


def test_db02_t01_t11_metadata_accepts_valid_membership(database: Engine) -> None:
    with database.begin() as conn:
        conn.execute(insert(ProjectMember), member())
        assert conn.scalar(select(ProjectMember.user_id)) == UA


@pytest.mark.parametrize("project,user", [(PB, UA), (PA, UB)])
def test_db02_t02_t03_foreign_parent_rejected(
    database: Engine, project: uuid.UUID, user: uuid.UUID
) -> None:
    with pytest.raises(IntegrityError), database.begin() as conn:
        conn.execute(insert(ProjectMember), member(project, user))


@pytest.mark.parametrize("values", [dict(tenant_id=B), dict(project_id=PB), dict(user_id=UB)])
def test_db02_t04_invalid_update_preserves_original(
    database: Engine, values: dict[str, uuid.UUID]
) -> None:
    with database.begin() as conn:
        conn.execute(insert(ProjectMember), member())
    with pytest.raises(IntegrityError), database.begin() as conn:
        conn.execute(update(ProjectMember).values(**values))
    with database.connect() as conn:
        assert conn.execute(
            select(ProjectMember.tenant_id, ProjectMember.project_id, ProjectMember.user_id)
        ).one() == (A, PA, UA)


def test_db02_t05_duplicate_membership_still_refused(database: Engine) -> None:
    with database.begin() as conn:
        conn.execute(insert(ProjectMember), member())
    with pytest.raises(IntegrityError), database.begin() as conn:
        conn.execute(insert(ProjectMember), {**member(), "id": uuid.uuid4()})


@pytest.mark.parametrize("parent", [Project, User])
def test_db02_t06_both_cascade_paths_preserved(
    database: Engine, parent: type[Project] | type[User]
) -> None:
    with database.begin() as conn:
        conn.execute(insert(ProjectMember), member())
        conn.execute(delete(parent).where(parent.id == (PA if parent is Project else UA)))
        assert conn.scalar(select(ProjectMember.id)) is None
