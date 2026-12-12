# ruff: noqa: E501
"""JOB run grants may be tenant-scoped (no project) for TENANT_DURABLE and USER_ATTRIBUTED runs (RED review).

Tenant-wide masters import is the default admin flow and has no project to lock. `project_id` becomes
nullable; the composite (tenant, project) FK is MATCH SIMPLE so it is skipped when the project is NULL, and
the tenant-only FK `fk_job_run_grants_tenant_id_tenants` (0106) still pins the tenant. A SESSION_BOUND run acts
with a live user session on a project and keeps requiring one (CHECK). The routines that read and write
the grant (`bam_auth.create_job_run_grant_v1`, `job_run_capture_v1`, `renew_job_run_v1`, `revoke_job_run_v1`)
are replaced in the same review; they are installed by `tenancy.provisioning.install_job_authority`.

Revision ID: 0110_job_grant_tenant_scope
Revises: 0109_email_account_approval
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0110_job_grant_tenant_scope"
down_revision: str | None = "0109_email_account_approval"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE sbam.job_run_grants ALTER COLUMN project_id DROP NOT NULL")
    op.execute(
        "ALTER TABLE sbam.job_run_grants ADD CONSTRAINT ck_job_run_grants_session_bound_has_project "
        "CHECK (authority_class <> 'SESSION_BOUND' OR project_id IS NOT NULL)"
    )


def downgrade() -> None:
    op.execute(
        """
DO $$ BEGIN
 IF EXISTS (SELECT 1 FROM sbam.job_run_grants WHERE project_id IS NULL) THEN
  RAISE EXCEPTION 'downgrade refused: tenant-scope job run grants exist';
 END IF;
END $$
"""
    )
    op.execute(
        "ALTER TABLE sbam.job_run_grants DROP CONSTRAINT ck_job_run_grants_session_bound_has_project"
    )
    op.execute("ALTER TABLE sbam.job_run_grants ALTER COLUMN project_id SET NOT NULL")
