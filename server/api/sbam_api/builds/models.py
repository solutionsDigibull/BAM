"""`code_attempts`: one row per generation or correction of a Sub-Skill's code (TD §7.7, E11.2).

`(sub_skill_id, build_no, cycle, attempt)` is the build stage's idempotency key (TD §13.4), so a
retried activity finds its row instead of adding a second one. E11.2 writes the LLM bodies, the
`llm_calls` ids that produced them and the template used; assembly (E11.3) adds `bundle_key`,
`files`, `bundle_sha256` and the Black version + config hash that formatted it, the correction
loop (E11.4) adds `correction_reason`.

`manifest_id` is the `sub_skill_manifests` row the code was generated from, tied to it by the
tenant/project-scoped key `fk_code_attempts_manifest_scope`. Until 0107 (#1497) that key pointed at
`workflow_manifests`, though every writer stores a `sub_skill_manifests` id.
"""

import uuid
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, CheckConstraint, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, ProjectOwned, scope_key, scoped_fk, status_check

Json = JSON().with_variant(JSONB(), "postgresql")


class CodeAttemptStatus(StrEnum):
    BODIES_GENERATED = "BODIES_GENERATED"  # bodies passed the pre-check, ready to assemble
    PRECHECK_FAILED = "PRECHECK_FAILED"  # bodies rejected before assembly -> correction
    ASSEMBLED = "ASSEMBLED"  # E11.3: Black-formatted bundle stored, `bundle_key` + `files` set
    ASSEMBLY_FAILED = "ASSEMBLY_FAILED"  # E11.3: a file did not parse (AST_SYNTAX) -> correction


class CodeAttempt(ProjectOwned, Base):
    __tablename__ = "code_attempts"
    __table_args__ = (
        status_check(CodeAttemptStatus),
        CheckConstraint("attempt >= 0 AND attempt <= 2", name="attempt_range"),
        UniqueConstraint("tenant_id", "sub_skill_id", "build_no", "cycle", "attempt"),
        scope_key(),
        scoped_fk("code_attempts", "workflow_id", "workflows"),
        scoped_fk("code_attempts", "sub_skill_id", "sub_skills"),
        scoped_fk("code_attempts", "manifest_id", "sub_skill_manifests"),
    )

    workflow_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    sub_skill_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    manifest_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    build_no: Mapped[int] = mapped_column(Integer)
    cycle: Mapped[int] = mapped_column(Integer)
    attempt: Mapped[int] = mapped_column(Integer)  # 0 first pass, 1..2 after a correction
    template_name: Mapped[str] = mapped_column(String(100))
    template_version: Mapped[str] = mapped_column(String(40))
    template_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(30))
    # CodeBodies as validated: {action_body, check_body, state_queries, helpers}
    bodies: Mapped[dict[str, Any]] = mapped_column(Json)
    llm_call_ids: Mapped[list[str]] = mapped_column(Json, default=list)
    trace_id: Mapped[str] = mapped_column(String(64))
    findings: Mapped[list[dict[str, Any]]] = mapped_column(Json, default=list)
    bundle_key: Mapped[str | None] = mapped_column(String(1024))  # E11.3
    files: Mapped[dict[str, str] | None] = mapped_column(Json)  # E11.3: path -> sha256
    bundle_sha256: Mapped[str | None] = mapped_column(String(64))  # E11.3: RFC 8785 of `files`
    black_version: Mapped[str | None] = mapped_column(String(40))  # E11.3
    black_config_sha256: Mapped[str | None] = mapped_column(String(64))  # E11.3
    correction_reason: Mapped[str | None] = mapped_column(Text)  # E11.4
