"""D04 additive tenant-root metadata and enforced SQLite compatibility; PG tested separately."""

import uuid

import pytest
from alembic.script import ScriptDirectory
from sbam_api.db.base import Base
from sbam_api.db.migrate import config
from sbam_api.identity.models import Tenant
from sbam_api.projects.models import Project, ProjectMember
from sbam_contracts.state_machines import ProjectPipelineState
from sqlalchemy import Engine, delete, insert, select
from sqlalchemy.exc import IntegrityError
from test_project_membership_integrity import MEMBER, PA, UA, A

pytest_plugins = ("test_project_membership_integrity",)


def project(tenant: uuid.UUID) -> dict[str, object]:
    identity = uuid.uuid4()
    return dict(
        id=identity,
        tenant_id=tenant,
        name=str(identity),
        row_version=1,
        state=next(iter(ProjectPipelineState)).value,
    )


def test_root_t01_valid_project_keeps_existing_tenant_and_ids(database: Engine) -> None:
    record = project(A)
    with database.begin() as conn:
        conn.execute(insert(Project), record)
    with database.connect() as conn:
        assert conn.execute(
            select(Project.id, Project.tenant_id).where(Project.id == record["id"])
        ).one() == (record["id"], A)


def test_root_t02_orphan_insert_refuses_without_repairing_existing_rows(database: Engine) -> None:
    with pytest.raises(IntegrityError), database.begin() as conn:
        conn.execute(insert(Project), project(uuid.uuid4()))
    with database.connect() as conn:
        assert conn.scalar(select(Project.tenant_id).where(Project.id == PA)) == A
        assert conn.scalar(select(Tenant.id).where(Tenant.id == A)) == A


def test_root_t03_tenant_delete_restricts_and_preserves_member_relationships(
    database: Engine,
) -> None:
    with database.begin() as conn:
        conn.execute(
            insert(ProjectMember),
            dict(
                id=MEMBER,
                tenant_id=A,
                project_id=PA,
                user_id=UA,
                row_version=1,
            ),
        )
    with pytest.raises(IntegrityError), database.begin() as conn:
        conn.execute(delete(Tenant).where(Tenant.id == A))
    with database.connect() as conn:
        assert conn.scalar(select(Tenant.id).where(Tenant.id == A)) == A
        assert conn.scalar(select(Project.id).where(Project.id == PA)) == PA
        assert conn.scalar(select(ProjectMember.id).where(ProjectMember.id == MEMBER)) == MEMBER


def test_root_t04_metadata_exact_key_and_existing_cascades_preserved() -> None:
    constraints = {x.name: x for x in Base.metadata.tables["sbam.projects"].foreign_key_constraints}
    root = constraints["fk_projects_tenant_id_tenants"]
    assert [x.name for x in root.columns] == ["tenant_id"]
    assert [x.target_fullname for x in root.elements] == ["tenants.id"]
    assert root.ondelete == "RESTRICT"
    member_constraints = {
        x.name: x for x in Base.metadata.tables["sbam.project_members"].foreign_key_constraints
    }
    assert member_constraints["fk_project_members_tenant_project"].ondelete == "CASCADE"
    assert member_constraints["fk_project_members_tenant_user"].ondelete == "CASCADE"


def test_root_t05_fresh_integration_lineage_has_one_head_without_private_ancestors() -> None:
    scripts = ScriptDirectory.from_config(config())
    assert len(scripts.get_heads()) == 1
    current = scripts.get_revision("0084_project_tenant_root")
    assert current is not None and current.down_revision == "0083_project_member_scope"
    revisions = {item.revision for item in scripts.walk_revisions()}
    assert (
        not {"0084_tenant_placements", "0085_metering_ingress", "0087_actual_expenses"} & revisions
    )
