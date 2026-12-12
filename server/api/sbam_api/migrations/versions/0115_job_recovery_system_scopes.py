# ruff: noqa: E501
"""Job grants carry the recovery fence; system-initiated runs get a scope catalog (RED-approved shape, a37f03).

`job_run_grants.recovery_generation/deployment_id` are stamped at mint from the externally leased recovery permit (the
human lease does the same). `job_run_capture_v1` refuses a grant whose stamp is NULL (minted before this fence), older,
or from another deployment, so a restored database cannot resurrect job authority (recovery-fence contract RF1-RF2).
`job_system_scopes` bounds which system workloads may self-start (`mint_system_job_grant_v1`); user-attributed scopes are
deliberately absent. Written only by this migration (routines have SELECT only).

Revision ID: 0115_job_recovery_system_scopes
Revises: 0114_job_run_lineage
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0115_job_recovery_system_scopes"
down_revision: str | Sequence[str] | None = "0114_job_run_lineage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE sbam.job_run_grants ADD COLUMN recovery_generation BIGINT, ADD COLUMN deployment_id TEXT"
    )
    op.execute(
        "ALTER TABLE sbam.job_run_grants ADD CONSTRAINT ck_job_run_grants_recovery_pair "
        "CHECK ((recovery_generation IS NULL) = (deployment_id IS NULL) AND (recovery_generation IS NULL OR recovery_generation >= 0))"
    )
    op.execute("""
CREATE TABLE sbam.job_system_scopes (
	scope VARCHAR(48) NOT NULL,
	max_seconds INTEGER NOT NULL,
	project_required BOOLEAN NOT NULL,
	CONSTRAINT pk_job_system_scopes PRIMARY KEY (scope),
	CONSTRAINT ck_job_system_scopes_scope_shape CHECK (scope ~ '^[a-z][a-z_]{0,47}$'),
	CONSTRAINT ck_job_system_scopes_max_seconds CHECK (max_seconds BETWEEN 60 AND 86400)
)
""")
    op.execute("""
INSERT INTO sbam.job_system_scopes(scope, max_seconds, project_required) VALUES
 ('ingest_version', 21600, true), ('start_waiting', 3600, false), ('derived_sweep', 3600, false), ('purge_deleted', 3600, false)
""")


def downgrade() -> None:
    op.execute("DROP TABLE sbam.job_system_scopes")
    op.execute("ALTER TABLE sbam.job_run_grants DROP CONSTRAINT ck_job_run_grants_recovery_pair")
    op.execute(
        "ALTER TABLE sbam.job_run_grants DROP COLUMN deployment_id, DROP COLUMN recovery_generation"
    )
