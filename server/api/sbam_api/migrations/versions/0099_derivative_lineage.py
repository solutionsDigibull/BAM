"""Derived-data authority lineage for LLM answers.

`llm_derivatives` was keyed by the input bytes and the tenant only, so an answer produced under one
project (or one user's private draft) could be served to another project or user that happened to
submit identical bytes, survived the deletion of its source, and skipped the other project's
admission and attribution. This revision makes the answer project-owned, adds visibility and an
optional private owner, and adds source lineage and a per-source epoch (publication fence).

Existing rows carry no lineage and cannot be given one. They are a regenerable cache (a miss only
costs one model call) and their cache keys are unreachable under the new scope-bound key anyway, so
the cache and the transient in-flight holds are CLEARED rather than guessed at. Nothing else is
touched. Downgrade drops the lineage and restores the old shape (the cache stays empty).
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0099_derivative_lineage"
down_revision: str | Sequence[str] | None = "0097_workspace_memberships"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "sbam"


def _standard_columns() -> list[sa.Column[Any]]:
    return [
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("created_by", sa.String(255)),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
    ]


def _standard_constraints(table: str) -> list[sa.schema.SchemaItem]:
    return [
        sa.CheckConstraint("row_version >= 1", name=op.f(f"ck_{table}_row_version_positive")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            [f"{S}.tenants.id"],
            name=op.f(f"fk_{table}_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            [f"{S}.projects.tenant_id", f"{S}.projects.id"],
            name=op.f(f"fk_{table}_tenant_project"),
            ondelete="RESTRICT",
        ),
    ]


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("DELETE FROM sbam.llm_inflight"))
    bind.execute(sa.text("DELETE FROM sbam.llm_derivatives"))
    op.add_column(
        "llm_derivatives",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        schema=S,
    )
    op.add_column(
        "llm_derivatives",
        sa.Column("visibility", sa.String(16), server_default="PROJECT", nullable=False),
        schema=S,
    )
    op.add_column("llm_derivatives", sa.Column("owner_user_id", sa.Uuid()), schema=S)
    op.create_index("ix_llm_derivatives_project_id", "llm_derivatives", ["project_id"], schema=S)
    op.create_check_constraint(
        op.f("ck_llm_derivatives_visibility_valid"),
        "llm_derivatives",
        "visibility IN ('PROJECT', 'PRIVATE')",
        schema=S,
    )
    op.create_check_constraint(
        op.f("ck_llm_derivatives_private_has_owner"),
        "llm_derivatives",
        "(visibility = 'PRIVATE') = (owner_user_id IS NOT NULL)",
        schema=S,
    )
    op.create_foreign_key(
        op.f("fk_llm_derivatives_tenant_project"),
        "llm_derivatives",
        "projects",
        ["tenant_id", "project_id"],
        ["tenant_id", "id"],
        source_schema=S,
        referent_schema=S,
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_llm_derivatives_tenant_owner",
        "llm_derivatives",
        "users",
        ["tenant_id", "owner_user_id"],
        ["tenant_id", "id"],
        source_schema=S,
        referent_schema=S,
        ondelete="RESTRICT",
    )

    op.create_table(
        "llm_derivative_sources",
        *_standard_columns(),
        sa.Column("derivative_id", sa.Uuid(), nullable=False),
        sa.Column("source_kind", sa.String(40), nullable=False),
        sa.Column("source_id", sa.String(64), nullable=False),
        *_standard_constraints("llm_derivative_sources"),
        sa.ForeignKeyConstraint(
            ["derivative_id"],
            [f"{S}.llm_derivatives.id"],
            name="fk_llm_derivative_sources_derivative",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "derivative_id",
            "source_kind",
            "source_id",
            name=op.f("uq_llm_derivative_sources_derivative_id_source_kind_source_id"),
        ),
        schema=S,
    )
    op.create_index(
        "ix_llm_derivative_sources_tenant_id", "llm_derivative_sources", ["tenant_id"], schema=S
    )
    op.create_index(
        "ix_llm_derivative_sources_project_id", "llm_derivative_sources", ["project_id"], schema=S
    )
    op.create_index(
        "ix_llm_derivative_sources_source",
        "llm_derivative_sources",
        ["tenant_id", "source_kind", "source_id"],
        schema=S,
    )

    op.create_table(
        "llm_source_epochs",
        *_standard_columns(),
        sa.Column("source_kind", sa.String(40), nullable=False),
        sa.Column("source_id", sa.String(64), nullable=False),
        sa.Column("epoch", sa.Integer(), nullable=False),
        *_standard_constraints("llm_source_epochs"),
        sa.UniqueConstraint(
            "tenant_id",
            "source_kind",
            "source_id",
            name=op.f("uq_llm_source_epochs_tenant_id_source_kind_source_id"),
        ),
        schema=S,
    )
    op.create_index("ix_llm_source_epochs_tenant_id", "llm_source_epochs", ["tenant_id"], schema=S)
    op.create_index(
        "ix_llm_source_epochs_project_id", "llm_source_epochs", ["project_id"], schema=S
    )


def downgrade() -> None:
    bind = op.get_bind()
    op.drop_table("llm_source_epochs", schema=S)
    op.drop_table("llm_derivative_sources", schema=S)
    bind.execute(sa.text("DELETE FROM sbam.llm_inflight"))
    bind.execute(sa.text("DELETE FROM sbam.llm_derivatives"))
    op.drop_constraint(
        "fk_llm_derivatives_tenant_owner", "llm_derivatives", schema=S, type_="foreignkey"
    )
    op.drop_constraint(
        op.f("fk_llm_derivatives_tenant_project"), "llm_derivatives", schema=S, type_="foreignkey"
    )
    op.drop_constraint(
        op.f("ck_llm_derivatives_private_has_owner"), "llm_derivatives", schema=S, type_="check"
    )
    op.drop_constraint(
        op.f("ck_llm_derivatives_visibility_valid"), "llm_derivatives", schema=S, type_="check"
    )
    op.drop_index("ix_llm_derivatives_project_id", table_name="llm_derivatives", schema=S)
    op.drop_column("llm_derivatives", "owner_user_id", schema=S)
    op.drop_column("llm_derivatives", "visibility", schema=S)
    op.drop_column("llm_derivatives", "project_id", schema=S)
