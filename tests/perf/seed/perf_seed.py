"""E15.4-T02 (#138) seed: one synthetic project whose Workflow has >= 500 Sub-Skills, for the grid
load test. Test-only; never run against production.

The API cannot create Sub-Skills (they come from the LLM breakdown, and the CI/local LLM mock only
replays recorded answers), so this writes the rows the way the real code does: through the
tenant-scoped repositories and the state-machine service (`apply_create` / `apply_transition`, which
write the audit log), along the real path project -> knowledge READY -> SOW approved -> Workflow
(ISATVON_REVIEW) -> Macro Skills -> Sub-Skills (validated: VALID or INVALID). No raw SQL, no product
API change. Every Sub-Skill is a renamed copy of the ISA14 MS01.1 sample, with no data links between
them, so the Workflow DAG is valid (and flat).

The project lives in the tenant of the FDE the perf run logs in as (`--member-email`), because a
Keycloak user belongs to one tenant; that FDE is assigned to it. Use the dev/perf seed tenant only.

    cd server && DATABASE_URL=postgresql+psycopg://... \
      uv run python ../tests/perf/seed/perf_seed.py \
      --member-email fde-a1@example.com --prefix perf-t02
    # prints PROJECT_ID=... WORKFLOW_ID=... SUB_SKILLS=...; the same --prefix prints the same ids
    ... --prefix perf-t02 --cleanup     # archives the project (it leaves the FDE's lists)
"""

import argparse
import copy
import json
import os
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sbam_api.core.ids import uuid7
from sbam_api.db.repository import TenantContext
from sbam_api.db.session import make_engine, make_sessionmaker
from sbam_api.identity.models import User
from sbam_api.identity.repository import UserRepository, list_tenants
from sbam_api.isatvon.models import MacroSkill, SubSkill
from sbam_api.isatvon.repository import SubSkillRepository
from sbam_api.knowledge.service import allocate_version
from sbam_api.projects.models import Project, ProjectMember
from sbam_api.projects.repository import MemberRepository, ProjectRepository
from sbam_api.sow.models import SowVersion
from sbam_api.sow.repository import SowRepository, SowVersionRepository
from sbam_api.sow.service import Generation, record_generation
from sbam_api.state_machine import TransitionCommand, apply_create, apply_transition
from sbam_api.state_machine.service import SYSTEM_ACTOR_ID
from sbam_api.workflows.models import Workflow
from sbam_api.workflows.repository import WorkflowRepository
from sbam_contracts.canonical import sha256_of
from sbam_contracts.isatvon14 import (
    DEFAULT_LIBRARY_REGISTRY,
    FRAMEWORK_VERSION,
    validate_sub_skill,
)
from sbam_contracts.state_machines import Actor
from sbam_workers.isatvon.macros import macro_category
from sqlalchemy.orm import Session, sessionmaker

FIXTURES = Path(__file__).resolve().parents[3] / "server" / "tests" / "fixtures"
SOW_FIXTURE = FIXTURES / "sow" / "ms01_1_sow.json"
SUB_SKILL_FIXTURE = FIXTURES / "isa14" / "ms01_1_structured.json"
DEFAULT_SUB_SKILLS = 500  # PLAN §28 "ISATVON grid load <= 2 s for 500 Sub-Skills"
PER_MACRO = 20  # 25 Macro Skills x 20 Sub-Skills for the default 500


@dataclass(frozen=True)
class Seeded:
    project_id: uuid.UUID
    workflow_id: uuid.UUID
    sub_skills: int
    valid: int


def refuse_production(*values: str) -> None:
    """#138 safety check "Perf data synthetic; never on production"."""
    for value in values:
        if "prod" in value.lower():
            raise SystemExit("refusing to seed: a URL/DSN contains 'prod'")


def _key(prefix: str, *parts: object) -> str:
    return ":".join(("perf-seed", prefix, *(str(p) for p in parts)))


def _project_name(prefix: str) -> str:
    return f"{prefix} perf grid"


def _sub_skill(macro_order: int, n: int, category: str) -> dict[str, Any]:
    raw: dict[str, Any] = copy.deepcopy(
        json.loads(SUB_SKILL_FIXTURE.read_text("utf-8"))
    )
    meta = raw["skill_metadata"]
    meta["macro_category"] = category
    meta["skill_id"] = f"MS{macro_order:02d}.{n}_Perf_Skill_{n}"
    meta["skill_name"] = f"Perf Sub-Skill {macro_order}.{n}"
    return raw


def _projects(session: Session, ctx: TenantContext) -> list[Project]:
    repo, out, after = ProjectRepository(session, ctx), [], None
    while True:
        page = repo.page(after, 200)
        out += page[:200]
        if len(page) <= 200:
            return out
        after = page[199].id


def find_member(session: Session, email: str) -> User | None:
    """The user with this email, in whichever tenant it is (dev/perf DBs are small)."""
    after = None
    while True:
        tenants = list_tenants(session, after, 100)
        for tenant in tenants[:100]:
            users = UserRepository(session, TenantContext(tenant.id)).page(
                after=None, limit=10_000, role=None, active=True
            )
            found = next((u for u in users if u.email == email), None)
            if found is not None:
                return found
        if len(tenants) <= 100:
            return None
        after = tenants[99].id


def _existing(session: Session, ctx: TenantContext, prefix: str) -> Seeded | None:
    name = _project_name(prefix)
    project = next((p for p in _projects(session, ctx) if p.name == name), None)
    if project is None:
        return None
    pctx = TenantContext(ctx.tenant_id, project.id)
    workflow = next(iter(WorkflowRepository(session, pctx).of_project()), None)
    if workflow is None:
        return None
    subs = SubSkillRepository(session, pctx).of_workflow(workflow.id)
    valid = sum(1 for s in subs if s.state == "VALID")
    return Seeded(project.id, workflow.id, len(subs), valid)


def seed(
    sessions: sessionmaker[Session],
    *,
    tenant_id: uuid.UUID,
    member_id: uuid.UUID,
    prefix: str,
    sub_skills: int = DEFAULT_SUB_SKILLS,
    per_macro: int = PER_MACRO,
) -> Seeded:
    """The project, its approved SOW and a Workflow in ISATVON_REVIEW with `sub_skills` Sub-Skills.
    Idempotent by `prefix`: a project of that name already seeded is returned as it is.
    """
    cid = _key(prefix, "run")
    tctx = TenantContext(tenant_id)
    with sessions() as s:
        found = _existing(s, tctx, prefix)
        if found is not None:
            return found

        project = Project(name=_project_name(prefix), created_by=SYSTEM_ACTOR_ID)
        apply_create(
            s,
            tctx,
            project,
            event="create_project",
            actor=Actor.ADMIN,
            actor_id=SYSTEM_ACTOR_ID,
            correlation_id=cid,
        )
        ctx = TenantContext(tenant_id, project.id)
        MemberRepository(s, tctx).add(
            ProjectMember(project_id=project.id, user_id=member_id)
        )

        kv = allocate_version(
            s,
            ctx,
            run_id=uuid7(),
            event="build_started",
            actor=Actor.SYSTEM,
            actor_id=SYSTEM_ACTOR_ID,
            correlation_id=cid,
        )
        _system(s, ctx, kv, "build_ready", cid)

        doc = json.loads(SOW_FIXTURE.read_text("utf-8"))
        version = record_generation(
            s, ctx, Generation(uuid7(), kv.id, doc, None), correlation_id=cid
        )
        apply_transition(
            s,
            ctx,
            TransitionCommand(
                model=SowVersion,
                entity_id=version.id,
                event="approve",
                actor=Actor.FDE,
                actor_id=str(member_id),
                correlation_id=cid,
            ),
        )
        versions = SowVersionRepository(s, ctx)
        version.approved_by = str(member_id)
        versions.update(version, version.row_version)
        sows = SowRepository(s, ctx)
        sow = sows.of_project(for_update=True)
        if sow is None:
            raise RuntimeError("record_generation left no SOW row")
        sow.approved_version_id = version.id
        sows.update(sow, sow.row_version)

        workflow = Workflow(
            id=uuid7(),
            sow_version_id=version.id,
            major=1,
            version="1.0.0",
            name=f"{project.name} v1",
            created_by="SYSTEM",
        )
        apply_create(
            s,
            ctx,
            workflow,
            event="sow_approved",
            actor=Actor.SYSTEM,
            actor_id=SYSTEM_ACTOR_ID,
            correlation_id=cid,
        )
        _system(s, ctx, workflow, "start_extraction", cid)
        _system(s, ctx, workflow, "extraction_completed", cid)

        total = valid = 0
        macros = -(-sub_skills // per_macro)
        for order in range(1, macros + 1):
            category = macro_category(order, f"Perf Agent {order}")
            macro = MacroSkill(
                id=uuid7(),
                workflow_id=workflow.id,
                sow_version_id=version.id,
                macro_category=category,
                name=f"Perf Agent {order}",
                description="Synthetic Macro Skill for the grid load test (#138).",
                order=order,
                sow_refs=["M-ACCESS"],
                agent_ref=None,
                validation_errors=[],
                created_by="SYSTEM",
            )
            apply_create(
                s,
                ctx,
                macro,
                event="extracted",
                actor=Actor.SYSTEM,
                actor_id=SYSTEM_ACTOR_ID,
                correlation_id=cid,
            )
            for n in range(1, min(per_macro, sub_skills - total) + 1):
                raw = _sub_skill(order, n, category)
                findings = validate_sub_skill(
                    raw,
                    macro_category=category,
                    library_registry=DEFAULT_LIBRARY_REGISTRY,
                )
                sub = SubSkill(
                    id=uuid7(),
                    macro_skill_id=macro.id,
                    workflow_id=workflow.id,
                    skill_id=raw["skill_metadata"]["skill_id"],
                    skill_name=raw["skill_metadata"]["skill_name"],
                    order=n,
                    isatvon=raw,
                    isatvon_framework_version=FRAMEWORK_VERSION,
                    sow_refs=["F-ACCESS-1"],
                    validation_errors=[f.model_dump(mode="json") for f in findings],
                    content_sha256=sha256_of(raw).removeprefix("sha256:"),
                    created_by="SYSTEM",
                )
                apply_create(
                    s,
                    ctx,
                    sub,
                    event="extracted",
                    actor=Actor.SYSTEM,
                    actor_id=SYSTEM_ACTOR_ID,
                    correlation_id=cid,
                )
                _system(
                    s,
                    ctx,
                    sub,
                    "validation_failed" if findings else "validation_passed",
                    cid,
                )
                total += 1
                valid += not findings
        s.commit()
        return Seeded(project.id, workflow.id, total, valid)


def _system(s: Session, ctx: TenantContext, entity: Any, event: str, cid: str) -> None:
    apply_transition(
        s,
        ctx,
        TransitionCommand(
            model=type(entity),
            entity_id=entity.id,
            event=event,
            actor=Actor.SYSTEM,
            actor_id=SYSTEM_ACTOR_ID,
            correlation_id=cid,
        ),
    )


def cleanup(
    sessions: sessionmaker[Session], *, tenant_id: uuid.UUID, prefix: str
) -> bool:
    """Archive the seeded project (as Admin archive does); False when there is none."""
    tctx = TenantContext(tenant_id)
    with sessions() as s:
        found = _existing(s, tctx, prefix)
        if found is None:
            return False
        repo = ProjectRepository(s, tctx)
        project = repo.get_for_update(found.project_id)
        if project is None:
            raise RuntimeError("the seeded project vanished")
        project.status = "ARCHIVED"
        repo.update(project, project.row_version)
        s.commit()
        return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--member-email", required=True, help="the FDE the perf run logs in as"
    )
    parser.add_argument(
        "--prefix", required=True, help="names the project; reuse it to find it"
    )
    parser.add_argument("--sub-skills", type=int, default=DEFAULT_SUB_SKILLS)
    parser.add_argument(
        "--cleanup", action="store_true", help="archive the seeded project"
    )
    args = parser.parse_args(argv)
    dsn = os.environ.get("DATABASE_URL", "")
    if not dsn:
        raise SystemExit("set DATABASE_URL")
    refuse_production(dsn, args.prefix)
    sessions = make_sessionmaker(make_engine(dsn))
    with sessions() as s:
        user = find_member(s, args.member_email)
    if user is None:
        raise SystemExit(f"no user {args.member_email}: sign them in once first")
    if args.cleanup:
        done = cleanup(sessions, tenant_id=user.tenant_id, prefix=args.prefix)
        print("ARCHIVED" if done else "NOTHING_TO_CLEAN")
        return 0
    out = seed(
        sessions,
        tenant_id=user.tenant_id,
        member_id=user.id,
        prefix=args.prefix,
        sub_skills=args.sub_skills,
    )
    print(f"PROJECT_ID={out.project_id}")
    print(f"WORKFLOW_ID={out.workflow_id}")
    print(f"SUB_SKILLS={out.sub_skills} VALID={out.valid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
