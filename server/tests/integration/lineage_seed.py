"""The lineage a code attempt hangs from, seeded through the real models.

The composite foreign keys of migration 0090 want the tenant, its project, the workflow and the
Sub-Skill to agree on one (tenant, project), and the tenant must have its `tenants` row (0084). A
fixture that invents `workflow_id` / `sub_skill_id` values fails with a foreign-key error, so the
tests that need a `code_attempts` row (or a sandbox run, or a bundle) seed it here instead.
"""

import itertools
import uuid
from dataclasses import dataclass

from sbam_api.isatvon.models import MacroSkill, SubSkill
from sbam_api.sow.models import SowVersion
from sbam_api.workflows.models import Workflow
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .test_sow_approve_db import a_sow

SUB_SKILL_NO = itertools.count(1)  # (macro skill, order) and (workflow, skill_id) are unique


@dataclass(frozen=True)
class Lineage:
    """What a Sub-Skill of one tenant hangs from."""

    project_id: uuid.UUID
    workflow_id: uuid.UUID
    macro_skill_id: uuid.UUID


def seed_lineage(maker: sessionmaker[Session], tenant: uuid.UUID) -> Lineage:
    """The tenant, a project of it with a SOW version, and a workflow with a macro skill."""
    project_id, _ = a_sow(maker, tenant)
    with maker() as s:
        version = s.scalars(select(SowVersion).where(SowVersion.project_id == project_id)).one()
        workflow = Workflow(
            tenant_id=tenant,
            project_id=project_id,
            sow_version_id=version.id,
            major=1,
            version="1.0.0",
            name="E13.2",
            created_by="SYSTEM",
        )
        workflow.state = "ISATVON_REVIEW"
        s.add(workflow)
        s.flush()
        macro = MacroSkill(
            tenant_id=tenant,
            project_id=project_id,
            workflow_id=workflow.id,
            sow_version_id=version.id,
            macro_category="MS01_Access",
            name="Access",
            description="Access.",
            order=1,
            sow_refs=[],
            validation_errors=[],
        )
        macro.state = "PENDING"
        s.add(macro)
        s.commit()
        return Lineage(project_id, workflow.id, macro.id)


def add_sub_skill(session: Session, tenant: uuid.UUID, lineage: Lineage) -> SubSkill:
    """A new BUILDING Sub-Skill under the lineage's macro skill (flushed, not committed)."""
    n = next(SUB_SKILL_NO)
    sub_skill = SubSkill(
        tenant_id=tenant,
        project_id=lineage.project_id,
        macro_skill_id=lineage.macro_skill_id,
        workflow_id=lineage.workflow_id,
        skill_id=f"MS01.{n}_Sandbox",
        skill_name="Sandbox",
        order=n,
        isatvon={},
        sow_refs=[],
        content_sha256="0" * 64,
    )
    sub_skill.state = "BUILDING"
    session.add(sub_skill)
    session.flush()
    return sub_skill
