"""`projects`: admin-created and tenant-scoped; `state` is the ProjectPipeline state (TD §7.2).
`project_members`: the FDEs assigned to a project (E2.4).

Issues E3.1, E2.4.
"""

import uuid

from sbam_contracts.projects import GOAL_MAX, ProjectStatus
from sbam_contracts.state_machines import MachineName
from sqlalchemy import (
    JSON,
    Boolean,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, TenantOwned, scoped_fk, status_check
from sbam_api.state_machine import Stateful, state_check
from sbam_api.state_machine.registry import register_entity


class Project(Stateful, TenantOwned, Base):
    """`state` (exposed as `pipeline_state`) changes only through the state-machine service."""

    __tablename__ = "projects"
    __table_args__ = (
        status_check(ProjectStatus),
        state_check(MachineName.PROJECT_PIPELINE),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_projects_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
    )
    machine = MachineName.PROJECT_PIPELINE

    name: Mapped[str] = mapped_column(String(120))
    client_name: Mapped[str | None] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    context_notes: Mapped[str | None] = mapped_column(Text)  # Markdown; the client sanitises it
    # E3.6: Restricted master entries may enter this project's knowledge context (sbam-admin only).
    allow_restricted: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # #720: the FDE's goal ("Build an AI agent that automates ..."), written by an assigned FDE.
    goal: Mapped[str | None] = mapped_column(String(GOAL_MAX))
    # The project's domain tags ("Education", "CRM"): which slice of the platform catalog its
    # masters snapshot pins (untagged and General entries always). Empty: the whole catalog.
    domain_tags: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), default=list, server_default="[]"
    )
    status: Mapped[str] = mapped_column(String(20), default=ProjectStatus.ACTIVE.value)


# Unique per tenant ignoring case; the contract already trimmed the name.
Index("uq_projects_tenant_name_ci", Project.tenant_id, func.lower(Project.name), unique=True)


class ProjectMember(TenantOwned, Base):
    """Unassigning deletes the row (no soft delete); the audit log keeps the history."""

    __tablename__ = "project_members"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="fk_project_members_tenant_project",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_project_members_tenant_user",
            ondelete="CASCADE",
        ),
        scoped_fk("project_members", "user_id", "users", project=False, ondelete="CASCADE"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("projects.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(20), default="FDE")


# The pipeline's transition activity finds the projects table here (E10.1).
register_entity(MachineName.PROJECT_PIPELINE, Project)
