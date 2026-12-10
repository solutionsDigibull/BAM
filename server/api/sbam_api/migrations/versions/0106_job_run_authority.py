# ruff: noqa: E501
"""JOB authority: the run's grant and the per-activity job journal (docs/security/job-authority.md).

* `job_run_grants`: one row per execution (authority class, origin, lease window, revocation). The
  RUN is the unit of authority for durable background work, not a human session.
* `job_operations`: the append-only journal of one activity of one run (idempotent replay).

Both are written ONLY by the reviewed `bam_auth` routines (`db/auth_job_sql.py`, installed by
`tenancy.provisioning.install_job_authority`); this revision owns the tables. DDL is frozen text so a
later model edit cannot change what this revision creates.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0106_job_run_authority"
down_revision: str | Sequence[str] | None = "0105_auth_invalidation_horizon"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE sbam.job_run_grants (
	temporal_workflow_id VARCHAR(200) NOT NULL,
	temporal_run_id VARCHAR(64) NOT NULL,
	authority_class VARCHAR(16) NOT NULL,
	origin_user_id UUID,
	origin_admission_id UUID,
	started_at TIMESTAMP WITH TIME ZONE NOT NULL,
	lease_until TIMESTAMP WITH TIME ZONE NOT NULL,
	max_until TIMESTAMP WITH TIME ZONE NOT NULL,
	revoked_at TIMESTAMP WITH TIME ZONE,
	revoke_reason VARCHAR(24),
	revision INTEGER NOT NULL,
	project_id UUID NOT NULL,
	id UUID NOT NULL,
	tenant_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	created_by VARCHAR(255),
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	row_version INTEGER NOT NULL CONSTRAINT ck_job_run_grants_row_version_positive CHECK (row_version >= 1),
	deleted_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_job_run_grants PRIMARY KEY (id),
	CONSTRAINT uq_job_run_grants_tenant_id_project_id_id UNIQUE (tenant_id, project_id, id),
	CONSTRAINT uq_job_run_grants_tenant_id_temporal_workflow_id_tempor_86f1 UNIQUE (tenant_id, temporal_workflow_id, temporal_run_id),
	CONSTRAINT ck_job_run_grants_authority_class_valid CHECK (authority_class IN ('TENANT_DURABLE','USER_ATTRIBUTED','SESSION_BOUND')),
	CONSTRAINT ck_job_run_grants_origin_user_for_attributed CHECK ((authority_class = 'TENANT_DURABLE') OR origin_user_id IS NOT NULL),
	CONSTRAINT ck_job_run_grants_admission_only_for_session_bound CHECK ((authority_class = 'SESSION_BOUND') = (origin_admission_id IS NOT NULL)),
	CONSTRAINT ck_job_run_grants_lease_window CHECK (lease_until > started_at AND lease_until <= max_until),
	CONSTRAINT ck_job_run_grants_revocation_pair CHECK ((revoked_at IS NULL) = (revoke_reason IS NULL)),
	CONSTRAINT ck_job_run_grants_revoke_reason_valid CHECK (revoke_reason IS NULL OR revoke_reason IN ('cancelled','tenant_suspended','project_archived','origin_user_disabled','session_revoked','lease_expired','erased')),
	CONSTRAINT ck_job_run_grants_revision_positive CHECK (revision >= 1),
	CONSTRAINT fk_job_run_grants_tenant_project FOREIGN KEY(tenant_id, project_id) REFERENCES sbam.projects (tenant_id, id) ON DELETE RESTRICT,
	CONSTRAINT fk_job_run_grants_tenant_id_tenants FOREIGN KEY(tenant_id) REFERENCES sbam.tenants (id) ON DELETE RESTRICT
)
""")
    op.execute("""
CREATE INDEX ix_job_run_grants_project_id ON sbam.job_run_grants (project_id)
""")
    op.execute("""
CREATE INDEX ix_job_run_grants_tenant_id ON sbam.job_run_grants (tenant_id)
""")
    op.execute("""
CREATE TABLE sbam.job_operations (
	grant_id UUID NOT NULL,
	activity_id VARCHAR(200) NOT NULL,
	fingerprint VARCHAR(64) NOT NULL,
	outcome VARCHAR(8) NOT NULL,
	reason VARCHAR(64) NOT NULL,
	id UUID NOT NULL,
	tenant_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	created_by VARCHAR(255),
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	row_version INTEGER NOT NULL CONSTRAINT ck_job_operations_row_version_positive CHECK (row_version >= 1),
	deleted_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_job_operations PRIMARY KEY (id),
	CONSTRAINT uq_job_operations_tenant_id_grant_id_activity_id UNIQUE (tenant_id, grant_id, activity_id),
	CONSTRAINT ck_job_operations_outcome_valid CHECK (outcome IN ('allow','deny')),
	CONSTRAINT ck_job_operations_fingerprint_sha256 CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
	CONSTRAINT fk_job_operations_tenant_id_tenants FOREIGN KEY(tenant_id) REFERENCES sbam.tenants (id) ON DELETE RESTRICT,
	CONSTRAINT fk_job_operations_grant_id_job_run_grants FOREIGN KEY(grant_id) REFERENCES sbam.job_run_grants (id)
)
""")
    op.execute("""
CREATE INDEX ix_job_operations_tenant_id ON sbam.job_operations (tenant_id)
""")


def downgrade() -> None:
    op.execute("DROP TABLE sbam.job_operations")
    op.execute("DROP TABLE sbam.job_run_grants")
