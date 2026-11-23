"""E15.4-T02 (#138): the perf seed (`tests/perf/seed/perf_seed.py`) builds a Workflow of Sub-Skills
through the repositories and the state machine, idempotently by its prefix, and refuses prod.
"""

import importlib.util
import uuid
from pathlib import Path
from types import ModuleType

import pytest
from sbam_api.audit.models import AuditLog, NotificationOutbox
from sbam_api.core.ids import uuid7
from sbam_api.db.repository import TenantContext
from sbam_api.identity.models import Tenant, User
from sbam_api.isatvon.models import MacroSkill, SubSkill
from sbam_api.isatvon.repository import MacroSkillRepository, SubSkillRepository
from sbam_api.knowledge.models import KnowledgeVersion
from sbam_api.projects.models import Project, ProjectMember
from sbam_api.projects.repository import MemberRepository, ProjectRepository
from sbam_api.sow.models import Sow, SowVersion
from sbam_api.workflows.models import Workflow
from sbam_api.workflows.repository import WorkflowRepository
from sqlalchemy import create_engine, pool
from sqlalchemy.orm import Session, sessionmaker

REPO = Path(__file__).resolve().parents[3]


def load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


perf_seed = load("perf_seed_e15_4", REPO / "tests/perf/seed/perf_seed.py")
MODELS = (
    Tenant,
    User,
    Project,
    ProjectMember,
    KnowledgeVersion,
    Sow,
    SowVersion,
    Workflow,
    MacroSkill,
    SubSkill,
    AuditLog,
    NotificationOutbox,
)


@pytest.fixture
def world() -> tuple[sessionmaker[Session], uuid.UUID, uuid.UUID]:
    engine = create_engine(
        "sqlite://",
        poolclass=pool.StaticPool,
        connect_args={"check_same_thread": False},
        execution_options={"schema_translate_map": {"sbam": None}},
    )
    for model in MODELS:
        model.__table__.create(engine, checkfirst=True)  # type: ignore[attr-defined]
    sessions = sessionmaker(engine, expire_on_commit=False)
    tenant, member = uuid7(), uuid7()
    with sessions() as s:
        s.add(Tenant(id=tenant, name=f"perf-{tenant.hex[:6]}"))
        s.flush()
        s.add(
            User(
                id=member,
                tenant_id=tenant,
                keycloak_sub=str(member),
                email="fde@perf.test",
            )
        )
        s.commit()
    return sessions, tenant, member


def test_e15_4_t02_seed_builds_a_valid_workflow_and_is_idempotent(
    world: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    sessions, tenant, member = world
    first = perf_seed.seed(
        sessions,
        tenant_id=tenant,
        member_id=member,
        prefix="perf-x",
        sub_skills=7,
        per_macro=3,
    )
    assert (first.sub_skills, first.valid) == (7, 7)
    ctx = TenantContext(tenant, first.project_id)
    with sessions() as s:
        assert MemberRepository(s, TenantContext(tenant)).user_ids(first.project_id) == {member}
        workflow = WorkflowRepository(s, ctx).get(first.workflow_id)
        assert workflow is not None and workflow.state == "ISATVON_REVIEW"
        macros = MacroSkillRepository(s, ctx).of_workflow(first.workflow_id)
        assert [m.macro_category for m in macros] == [
            "MS01_Perf_Agent_1",
            "MS02_Perf_Agent_2",
            "MS03_Perf_Agent_3",
        ]
        subs = SubSkillRepository(s, ctx).of_workflow(first.workflow_id)
        assert {x.state for x in subs} == {"VALID"}
        assert len({x.skill_id for x in subs}) == 7  # unique ids, as the grid needs
    again = perf_seed.seed(sessions, tenant_id=tenant, member_id=member, prefix="perf-x")
    assert again == first  # the same prefix finds the same project, nothing added

    assert perf_seed.cleanup(sessions, tenant_id=tenant, prefix="perf-x") is True
    with sessions() as s:
        project = ProjectRepository(s, TenantContext(tenant)).get(first.project_id)
        assert project is not None and project.status == "ARCHIVED"
    assert perf_seed.find_member(sessions(), "fde@perf.test") is not None


@pytest.mark.parametrize("dsn", ["postgresql://u@db.prod.internal/sbam", "postgresql://PROD/x"])
def test_e15_4_t02_seed_refuses_production(dsn: str) -> None:
    with pytest.raises(SystemExit, match="prod"):
        perf_seed.refuse_production(dsn)
