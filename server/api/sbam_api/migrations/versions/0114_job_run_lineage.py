# ruff: noqa: E501
"""JOB run lineage (RED-approved; docs/security/job-lineage-candidate.md).

A durable run tree (a pipeline and its ingest/build children) acts under ONE run grant. `job_run_lineage` records
which (workflow, run) identities belong to that grant's tree: a ROOT row (written with the grant), an INTENT row
(the parent's authorized, persisted intent to start a child with a deterministic workflow id, run id unknown) and
BOUND rows (the actual run ids, bound under the parent's current authority). `job_spawn_policy` states which parent
scope may spawn which child scope: membership alone never authorizes a child. Both tables are written only by the
reviewed `bam_auth` routines. Revocation of the grant cascades to the whole tree (all rows resolve to the one grant).

Revision ID: 0114_job_run_lineage
Revises: 0107_code_attempt_manifest_fk
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0114_job_run_lineage"
down_revision: str | Sequence[str] | None = "0113_embedding_cache_scope"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE sbam.job_run_grants ADD CONSTRAINT uq_job_run_grants_tenant_id_id UNIQUE (tenant_id, id)"
    )
    op.execute("""
CREATE TABLE sbam.job_spawn_policy (
	parent_scope VARCHAR(48) NOT NULL,
	child_scope VARCHAR(48) NOT NULL,
	CONSTRAINT pk_job_spawn_policy PRIMARY KEY (parent_scope, child_scope),
	CONSTRAINT ck_job_spawn_policy_scope_shape CHECK (parent_scope ~ '^[a-z][a-z_]{0,47}$' AND child_scope ~ '^[a-z][a-z_]{0,47}$')
)
""")
    op.execute("""
INSERT INTO sbam.job_spawn_policy(parent_scope, child_scope) VALUES
 ('pipeline','ingest_version'), ('pipeline','sub_skill_build'), ('masters_scan','master_document')
""")
    op.execute("""
CREATE TABLE sbam.job_run_lineage (
	grant_id UUID NOT NULL,
	workflow_id VARCHAR(200) NOT NULL,
	run_id VARCHAR(64),
	expected_run_id VARCHAR(64),
	parent_workflow_id VARCHAR(200),
	parent_run_id VARCHAR(64),
	operation_scope VARCHAR(48) NOT NULL,
	state VARCHAR(8) NOT NULL,
	id UUID NOT NULL,
	tenant_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	created_by VARCHAR(255),
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	row_version INTEGER NOT NULL CONSTRAINT ck_job_run_lineage_row_version_positive CHECK (row_version >= 1),
	deleted_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_job_run_lineage PRIMARY KEY (id),
	CONSTRAINT ck_job_run_lineage_state_valid CHECK (state IN ('INTENT','BOUND')),
	CONSTRAINT ck_job_run_lineage_run_iff_bound CHECK ((state = 'BOUND') = (run_id IS NOT NULL)),
	CONSTRAINT ck_job_run_lineage_intent_expects_run CHECK ((state = 'INTENT') = (expected_run_id IS NOT NULL)),
	CONSTRAINT ck_job_run_lineage_intent_has_parent CHECK (state <> 'INTENT' OR (parent_workflow_id IS NOT NULL AND parent_run_id IS NOT NULL)),
	CONSTRAINT ck_job_run_lineage_parent_pair CHECK ((parent_workflow_id IS NULL) = (parent_run_id IS NULL)),
	CONSTRAINT ck_job_run_lineage_scope_shape CHECK (operation_scope ~ '^[a-z][a-z_]{0,47}$'),
	CONSTRAINT fk_job_run_lineage_tenant_id_tenants FOREIGN KEY(tenant_id) REFERENCES sbam.tenants (id) ON DELETE RESTRICT,
	CONSTRAINT fk_job_run_lineage_tenant_grant FOREIGN KEY(tenant_id, grant_id) REFERENCES sbam.job_run_grants (tenant_id, id) ON DELETE RESTRICT
)
""")
    op.execute("CREATE INDEX ix_job_run_lineage_tenant_id ON sbam.job_run_lineage (tenant_id)")
    op.execute(
        "CREATE INDEX ix_job_run_lineage_grant_id ON sbam.job_run_lineage (tenant_id, grant_id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_job_run_lineage_run ON sbam.job_run_lineage (tenant_id, workflow_id, run_id) WHERE run_id IS NOT NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_job_run_lineage_intent ON sbam.job_run_lineage (tenant_id, workflow_id) WHERE state = 'INTENT'"
    )


def downgrade() -> None:
    op.execute("DROP TABLE sbam.job_run_lineage")
    op.execute("DROP TABLE sbam.job_spawn_policy")
    op.execute("ALTER TABLE sbam.job_run_grants DROP CONSTRAINT uq_job_run_grants_tenant_id_id")
