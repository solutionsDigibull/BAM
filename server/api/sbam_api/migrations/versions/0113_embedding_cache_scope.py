# ruff: noqa: E501, S608
"""embedding_cache: project-scoped, visibility-bound, retire-by-source (C4b, derived-data M7; provisional number).

`embedding_cache` was keyed by (tenant, text hash, model, size): a vector written while embedding one project's document was
served to every other project of the tenant that embedded the same text, with no record of whose authority produced it and no
way to retire it except the final document purge. This revision makes the vector project-owned (composite FK to the project),
adds `visibility` (`PROJECT`, or `PRIVATE` with a required `owner_user_id`, the `llm_derivatives` shape) and keys uniqueness by
the scope: one row per (tenant, project, text, model, size) for PROJECT rows, and per (tenant, project, owner, text, model,
size) for PRIVATE rows. `document_version_id` stays the source: the writer guards on a live version and the delete retires it.

Existing rows carry no project and cannot be given one. The table is a regenerable cache (a miss costs one embedding call), so
it is CLEARED rather than guessed at, as 0099 did for `llm_derivatives`. Downgrade restores the old shape (the cache stays empty).

Revision ID: 0113_embedding_cache_scope
Revises: 0112_assistant_thread_lineage
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0113_embedding_cache_scope"
down_revision: str | None = "0112_assistant_thread_lineage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

T = "sbam.embedding_cache"


def upgrade() -> None:
    op.execute(f"DELETE FROM {T}")
    op.execute(
        f"ALTER TABLE {T} DROP CONSTRAINT uq_embedding_cache_tenant_id_text_sha256_model_dims"
    )
    op.execute(f"ALTER TABLE {T} ADD COLUMN project_id uuid NOT NULL")
    op.execute(f"ALTER TABLE {T} ADD COLUMN visibility varchar(16) NOT NULL DEFAULT 'PROJECT'")
    op.execute(f"ALTER TABLE {T} ADD COLUMN owner_user_id uuid")
    op.execute(
        f"ALTER TABLE {T} ADD CONSTRAINT ck_embedding_cache_visibility_valid CHECK (visibility IN ('PROJECT', 'PRIVATE'))"
    )
    op.execute(
        f"ALTER TABLE {T} ADD CONSTRAINT ck_embedding_cache_private_has_owner CHECK ((visibility = 'PRIVATE') = (owner_user_id IS NOT NULL))"
    )
    op.execute(
        f"ALTER TABLE {T} ADD CONSTRAINT fk_embedding_cache_tenant_project FOREIGN KEY (tenant_id, project_id) "
        "REFERENCES sbam.projects (tenant_id, id) ON DELETE RESTRICT"
    )
    op.execute(
        f"ALTER TABLE {T} ADD CONSTRAINT fk_embedding_cache_tenant_owner FOREIGN KEY (tenant_id, owner_user_id) "
        "REFERENCES sbam.users (tenant_id, id) ON DELETE RESTRICT"
    )
    op.execute(f"CREATE INDEX ix_embedding_cache_project_id ON {T} (project_id)")
    op.execute(
        f"CREATE UNIQUE INDEX uq_embedding_cache_project_scope ON {T} (tenant_id, project_id, text_sha256, model, dims) "
        "WHERE visibility = 'PROJECT'"
    )
    op.execute(
        f"CREATE UNIQUE INDEX uq_embedding_cache_private_scope ON {T} (tenant_id, project_id, owner_user_id, text_sha256, model, dims) "
        "WHERE visibility = 'PRIVATE'"
    )


def downgrade() -> None:
    op.execute(f"DELETE FROM {T}")
    for name in (
        "uq_embedding_cache_private_scope",
        "uq_embedding_cache_project_scope",
        "ix_embedding_cache_project_id",
    ):
        op.execute(f"DROP INDEX sbam.{name}")
    for name in (
        "fk_embedding_cache_tenant_owner",
        "fk_embedding_cache_tenant_project",
        "ck_embedding_cache_private_has_owner",
        "ck_embedding_cache_visibility_valid",
    ):
        op.execute(f"ALTER TABLE {T} DROP CONSTRAINT {name}")
    for column in ("owner_user_id", "visibility", "project_id"):
        op.execute(f"ALTER TABLE {T} DROP COLUMN {column}")
    op.execute(
        f"ALTER TABLE {T} ADD CONSTRAINT uq_embedding_cache_tenant_id_text_sha256_model_dims UNIQUE (tenant_id, text_sha256, model, dims)"
    )
