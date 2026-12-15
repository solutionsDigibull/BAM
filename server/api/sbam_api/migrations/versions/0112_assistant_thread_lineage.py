# ruff: noqa: E501
"""Assistant threads: private owner, visibility and the membership grant they were written under (C4b, derived-data M7).

A thread is one user's private chat for one project. Until now nothing in the row said so beyond `user_id`, and a thread
outlived the membership that justified it (a removed member's chat was still stored and reappeared on re-assignment).

* `visibility` is `PRIVATE` and nothing else (CHECK): there is no shared thread.
* `owner_user_id` is the owner and must equal `user_id` (CHECK), so the owner cannot drift from the key the store is read by.
* `membership_id` points at the `project_members` row the thread was last written under. Unassigning deletes that row, and the
  FK's `ON DELETE SET NULL` retires the thread's authority in the same transaction with no extra privilege (referential actions
  run as the table owner). A thread whose `membership_id` is NULL or is not the caller's current assignment is stale: reads treat
  it as empty and the next save replaces it. Re-assignment therefore never resurrects an old conversation.

Existing rows keep the thread of a user who is still assigned (`membership_id` backfilled from the current assignment); the rest
are stale from the start. Downgrade drops the three columns.

Revision ID: 0112_assistant_thread_lineage
Revises: 0111_job_grant_tenant_scope
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0112_assistant_thread_lineage"
down_revision: str | None = "0111_job_grant_tenant_scope"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE sbam.assistant_threads ADD COLUMN visibility varchar(16) NOT NULL DEFAULT 'PRIVATE'"
    )
    op.execute("ALTER TABLE sbam.assistant_threads ADD COLUMN owner_user_id uuid")
    op.execute("UPDATE sbam.assistant_threads SET owner_user_id = user_id")
    op.execute("ALTER TABLE sbam.assistant_threads ALTER COLUMN owner_user_id SET NOT NULL")
    op.execute("ALTER TABLE sbam.assistant_threads ADD COLUMN membership_id uuid")
    op.execute(
        "UPDATE sbam.assistant_threads t SET membership_id = m.id FROM sbam.project_members m "
        "WHERE m.tenant_id = t.tenant_id AND m.project_id = t.project_id AND m.user_id = t.user_id"
    )
    op.execute(
        "ALTER TABLE sbam.assistant_threads ADD CONSTRAINT ck_assistant_threads_visibility_private CHECK (visibility = 'PRIVATE')"
    )
    op.execute(
        "ALTER TABLE sbam.assistant_threads ADD CONSTRAINT ck_assistant_threads_owner_is_user CHECK (owner_user_id = user_id)"
    )
    op.execute(
        "ALTER TABLE sbam.assistant_threads ADD CONSTRAINT fk_assistant_threads_membership_id_project_members "
        "FOREIGN KEY (membership_id) REFERENCES sbam.project_members (id) ON DELETE SET NULL"
    )
    op.execute(
        "CREATE INDEX ix_assistant_threads_membership_id ON sbam.assistant_threads (membership_id)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX sbam.ix_assistant_threads_membership_id")
    op.execute(
        "ALTER TABLE sbam.assistant_threads DROP CONSTRAINT fk_assistant_threads_membership_id_project_members"
    )
    op.execute(
        "ALTER TABLE sbam.assistant_threads DROP CONSTRAINT ck_assistant_threads_owner_is_user"
    )
    op.execute(
        "ALTER TABLE sbam.assistant_threads DROP CONSTRAINT ck_assistant_threads_visibility_private"
    )
    op.execute("ALTER TABLE sbam.assistant_threads DROP COLUMN membership_id")
    op.execute("ALTER TABLE sbam.assistant_threads DROP COLUMN owner_user_id")
    op.execute("ALTER TABLE sbam.assistant_threads DROP COLUMN visibility")
