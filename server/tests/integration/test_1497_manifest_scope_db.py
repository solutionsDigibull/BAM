"""#1497: `code_attempts.manifest_id` references `sub_skill_manifests`, by tenant and project.

0090 pointed the key at `workflow_manifests` while every writer stores a `sub_skill_manifests`
id; 0107 re-points it. These tests run on a scratch database of the Compose Postgres, because no
SQLite stand-in checks a composite key: the head state (what a real build meets) and the
0106 -> 0107 step with rows already in `code_attempts`.

Needs `make up` (Postgres); not part of the unit run.
"""

import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from sbam_api.builds.models import CodeAttempt
from sbam_api.core.ids import uuid7
from sbam_api.db.migrate import config
from sbam_api.db.session import make_engine, make_sessionmaker
from sbam_api.isatvon.models import MacroSkill, SubSkill
from sbam_api.manifests.models import SubSkillManifest, WorkflowManifestRow
from sbam_api.sow.models import SowVersion
from sbam_api.workflows.models import Workflow
from sqlalchemy import pool, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from .test_db import url
from .test_sow_approve_db import TENANT, a_sow

pytestmark = pytest.mark.integration

BEFORE, THIS = "0106_job_run_authority", "0107_code_attempt_manifest_fk"
FK = "fk_code_attempts_manifest_scope"
SCOPE_KEY = "uq_sub_skill_manifests_tenant_id_project_id_id"
SHA = "sha256:" + "c" * 64


def _scratch_db() -> Iterator[tuple[str, sessionmaker[Session]]]:
    """A fresh database owned by `sbam`; yields its name and a session factory, then drops it."""
    name = f"sbam_1497_{uuid.uuid4().hex[:10]}"
    admin = make_engine(url("postgres", "postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}" OWNER sbam'))
    engine = make_engine(url(database=name), poolclass=pool.NullPool)
    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("DATABASE_URL", url(database=name))
            yield name, make_sessionmaker(engine)
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture(scope="module")
def head_db() -> Iterator[sessionmaker[Session]]:
    for _, sessions in _scratch_db():
        command.upgrade(config(), "head")
        yield sessions


@pytest.fixture
def stepwise_db() -> Iterator[sessionmaker[Session]]:
    """A database at 0106, the last revision before the re-pointed key."""
    for _, sessions in _scratch_db():
        command.upgrade(config(), BEFORE)
        yield sessions


def a_sub_skill(
    sessions: sessionmaker[Session], tenant: uuid.UUID = TENANT
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    """A project, its Workflow, a Sub-Skill and its manifest: (project, workflow, sub, manifest)."""
    project_id, _ = a_sow(sessions, tenant)
    workflow_id, macro_id, sub_id, manifest_id = uuid7(), uuid7(), uuid7(), uuid7()
    with sessions() as s:
        version = s.scalars(select(SowVersion).where(SowVersion.project_id == project_id)).one()
        workflow = Workflow(
            id=workflow_id,
            tenant_id=tenant,
            project_id=project_id,
            sow_version_id=version.id,
            major=1,
            version="1.0.0",
            name="1497",
            created_by="SYSTEM",
        )
        workflow.state = "ISATVON_REVIEW"
        s.add(workflow)
        s.flush()
        macro = MacroSkill(
            id=macro_id,
            tenant_id=tenant,
            project_id=project_id,
            workflow_id=workflow_id,
            sow_version_id=version.id,
            macro_category="MS01_Investor_Registration_Access",
            name="Access",
            description="Access.",
            order=1,
            sow_refs=[],
            agent_ref=None,
            validation_errors=[],
        )
        macro.state = "PENDING"
        s.add(macro)
        s.flush()
        sub = SubSkill(
            id=sub_id,
            tenant_id=tenant,
            project_id=project_id,
            macro_skill_id=macro_id,
            workflow_id=workflow_id,
            skill_id="S-1497",
            skill_name="s1497",
            order=1,
            isatvon={},
            isatvon_framework_version="1.4",
            sow_refs=[],
            validation_errors=[],
            content_sha256="d" * 64,
        )
        sub.state = "BUILDING"
        s.add(sub)
        s.flush()
        s.add(
            SubSkillManifest(
                id=manifest_id,
                tenant_id=tenant,
                project_id=project_id,
                sub_skill_id=sub_id,
                build_no=1,
                cycle=0,
                attempt=0,
                manifest={},
                sha256=SHA,
                runtime_digest=SHA,
                created_by="SYSTEM",
            )
        )
        s.commit()
    return project_id, workflow_id, sub_id, manifest_id


def an_attempt(
    tenant: uuid.UUID,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    sub_id: uuid.UUID,
    manifest_id: uuid.UUID | None,
) -> CodeAttempt:
    return CodeAttempt(
        id=uuid7(),
        tenant_id=tenant,
        project_id=project_id,
        workflow_id=workflow_id,
        sub_skill_id=sub_id,
        manifest_id=manifest_id,
        build_no=1,
        cycle=0,
        attempt=0,
        template_name="fastmcp-loopy",
        template_version="1.0.1",
        template_sha256="0" * 64,
        status="BODIES_GENERATED",
        bodies={},
        trace_id="t",
        findings=[],
    )


def test_1497_t01_an_attempt_on_a_real_sub_skill_manifest_is_accepted(
    head_db: sessionmaker[Session],
) -> None:
    project_id, workflow_id, sub_id, manifest_id = a_sub_skill(head_db)
    attempt = an_attempt(TENANT, project_id, workflow_id, sub_id, manifest_id)
    with head_db() as s:
        s.add(attempt)
        s.commit()
    with head_db() as s:
        stored = s.get(CodeAttempt, attempt.id)
        assert stored is not None and stored.manifest_id == manifest_id


def test_1497_t02_an_attempt_without_a_manifest_is_accepted(
    head_db: sessionmaker[Session],
) -> None:
    """The column stays nullable: a NULL reference skips the composite check (MATCH SIMPLE)."""
    project_id, workflow_id, sub_id, _ = a_sub_skill(head_db)
    with head_db() as s:
        s.add(an_attempt(TENANT, project_id, workflow_id, sub_id, None))
        s.commit()


def test_1497_t03_an_attempt_on_a_missing_manifest_is_refused(
    head_db: sessionmaker[Session],
) -> None:
    project_id, workflow_id, sub_id, _ = a_sub_skill(head_db)
    with head_db() as s:
        s.add(an_attempt(TENANT, project_id, workflow_id, sub_id, uuid7()))
        with pytest.raises(IntegrityError, match=FK):
            s.commit()


def test_1497_t04_a_workflow_manifest_id_is_no_longer_a_valid_target(
    head_db: sessionmaker[Session],
) -> None:
    """The old target: a `workflow_manifests` row of that id does not satisfy the key any more."""
    project_id, workflow_id, sub_id, _ = a_sub_skill(head_db)
    workflow_manifest_id = uuid7()
    with head_db() as s:
        s.add(
            WorkflowManifestRow(
                id=workflow_manifest_id,
                tenant_id=TENANT,
                project_id=project_id,
                workflow_id=workflow_id,
                build_no=1,
                manifest={},
                sha256=SHA,
                created_by="SYSTEM",
            )
        )
        s.commit()
        s.add(an_attempt(TENANT, project_id, workflow_id, sub_id, workflow_manifest_id))
        with pytest.raises(IntegrityError, match=FK):
            s.commit()


def test_1497_t05_another_projects_manifest_is_refused(head_db: sessionmaker[Session]) -> None:
    project_id, workflow_id, sub_id, _ = a_sub_skill(head_db)
    _, _, _, other_project_manifest = a_sub_skill(head_db)  # same tenant, a second project
    with head_db() as s:
        s.add(an_attempt(TENANT, project_id, workflow_id, sub_id, other_project_manifest))
        with pytest.raises(IntegrityError, match=FK):
            s.commit()


def test_1497_t06_another_tenants_manifest_is_refused(head_db: sessionmaker[Session]) -> None:
    project_id, workflow_id, sub_id, _ = a_sub_skill(head_db)
    _, _, _, other_tenant_manifest = a_sub_skill(head_db, uuid.uuid4())
    with head_db() as s:
        s.add(an_attempt(TENANT, project_id, workflow_id, sub_id, other_tenant_manifest))
        with pytest.raises(IntegrityError, match=FK):
            s.commit()


def _fk_and_key(sessions: sessionmaker[Session]) -> tuple[str | None, bool | None, int]:
    """The definition of the key, whether it is validated, and how many scope keys exist."""
    with sessions() as s:
        row = s.execute(
            text(
                "SELECT pg_get_constraintdef(oid), convalidated FROM pg_constraint "
                "WHERE conname = :n AND conrelid = 'sbam.code_attempts'::regclass"
            ),
            {"n": FK},
        ).one_or_none()
        keys = s.scalar(
            text("SELECT count(*) FROM pg_constraint WHERE conname = :n AND contype = 'u'"),
            {"n": SCOPE_KEY},
        )
    return (row[0] if row else None), (row[1] if row else None), int(keys or 0)


def test_1497_t07_head_has_the_scope_key_and_a_validated_key_on_sub_skill_manifests(
    head_db: sessionmaker[Session],
) -> None:
    definition, validated, keys = _fk_and_key(head_db)
    assert definition is not None and "REFERENCES sub_skill_manifests(" in definition
    assert validated is True and keys == 1


def test_1497_t08_rows_with_a_real_manifest_survive_the_upgrade(
    stepwise_db: sessionmaker[Session],
) -> None:
    """What the old key allowed: an id that is also a `workflow_manifests` id. The row's
    `sub_skill_manifests` lineage is real, so 0107 keeps it and validates against it."""
    project_id, workflow_id, sub_id, manifest_id = a_sub_skill(stepwise_db)
    with stepwise_db() as s:
        s.add(
            WorkflowManifestRow(
                id=manifest_id,
                tenant_id=TENANT,
                project_id=project_id,
                workflow_id=workflow_id,
                build_no=1,
                manifest={},
                sha256=SHA,
                created_by="SYSTEM",
            )
        )
        s.flush()
        s.add(an_attempt(TENANT, project_id, workflow_id, sub_id, manifest_id))
        s.commit()
    assert "workflow_manifests" in (_fk_and_key(stepwise_db)[0] or "")
    command.upgrade(config(), THIS)
    definition, validated, keys = _fk_and_key(stepwise_db)
    assert "sub_skill_manifests" in (definition or "") and validated is True and keys == 1
    with stepwise_db() as s:
        assert s.scalars(select(CodeAttempt.manifest_id)).all() == [manifest_id]


def test_1497_t09_a_manifest_id_with_no_sub_skill_manifest_refuses_the_upgrade(
    stepwise_db: sessionmaker[Session],
) -> None:
    """No repair: the row is left as it is, nothing is changed, and the error names the key."""
    project_id, workflow_id, sub_id, _ = a_sub_skill(stepwise_db)
    orphan = uuid7()
    with stepwise_db() as s:
        s.add(
            WorkflowManifestRow(
                id=orphan,
                tenant_id=TENANT,
                project_id=project_id,
                workflow_id=workflow_id,
                build_no=1,
                manifest={},
                sha256=SHA,
                created_by="SYSTEM",
            )
        )
        s.flush()
        s.add(an_attempt(TENANT, project_id, workflow_id, sub_id, orphan))
        s.commit()
    with pytest.raises(RuntimeError, match=f"no repair attempted.*{FK}"):
        command.upgrade(config(), THIS)
    definition, _, keys = _fk_and_key(stepwise_db)
    assert "workflow_manifests" in (definition or "") and keys == 0
    with stepwise_db() as s:
        assert s.scalars(select(CodeAttempt.manifest_id)).all() == [orphan]
        assert s.scalar(text("SELECT version_num FROM sbam.alembic_version")) == BEFORE


def test_1497_t10_downgrade_restores_the_old_key_and_keeps_the_rows_and_reupgrades(
    stepwise_db: sessionmaker[Session],
) -> None:
    command.upgrade(config(), THIS)
    project_id, workflow_id, sub_id, manifest_id = a_sub_skill(stepwise_db)
    with stepwise_db() as s:
        s.add(an_attempt(TENANT, project_id, workflow_id, sub_id, manifest_id))
        s.commit()
    command.downgrade(config(), BEFORE)
    definition, validated, keys = _fk_and_key(stepwise_db)
    # NOT VALID, like 0090: the row written under 0107 has a `sub_skill_manifests` id the old
    # target cannot validate, and the downgrade must not fail on it.
    assert "REFERENCES workflow_manifests(" in (definition or "")
    assert validated is False and keys == 0
    with stepwise_db() as s:
        assert s.scalars(select(CodeAttempt.manifest_id)).all() == [manifest_id]
    command.upgrade(config(), THIS)
    definition, validated, keys = _fk_and_key(stepwise_db)
    assert "sub_skill_manifests" in (definition or "") and validated is True and keys == 1
