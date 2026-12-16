# ruff: noqa: E501
"""Job-grant recovery-generation reconciler (RED-approved, backlog item 2 / migration 0117).

0115 stamped `job_run_grants.recovery_generation`/`deployment_id` at mint and taught `job_run_capture_v1`
to refuse a stale stamp (RF1-RF2). That refusal is not a security hole -- fail-closed already works -- but
a legitimate recovery-generation bump or deployment rotation mid-flight permanently orphans every grant
minted under the earlier stamp: nothing marks them revoked, so they just sit until their own lease
naturally expires. This adds the `recovery_fenced` revoke reason and a system scope
(`recovery_reconcile`) for a new, tenant-scoped sweep routine
(`bam_auth.revoke_stale_recovery_grants_v1`, added in `db/auth_job_sql.py`, installed by
`tenancy.provisioning.install_job_authority`) that revokes exactly what `job_run_capture_v1` would already
refuse -- the identical RF1-RF2 predicate -- so the reconciler can never revoke a grant capture would
still accept.

Revision ID: 0117_job_recovery_reconciler
Revises: 0115_job_recovery_system_scopes
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0117_job_recovery_reconciler"
down_revision: str | Sequence[str] | None = "0115_job_recovery_system_scopes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE sbam.job_run_grants DROP CONSTRAINT ck_job_run_grants_revoke_reason_valid"
    )
    op.execute(
        "ALTER TABLE sbam.job_run_grants ADD CONSTRAINT ck_job_run_grants_revoke_reason_valid "
        "CHECK (revoke_reason IS NULL OR revoke_reason IN "
        "('cancelled','tenant_suspended','project_archived','origin_user_disabled','session_revoked','lease_expired','erased','recovery_fenced'))"
    )
    op.execute(
        "INSERT INTO sbam.job_system_scopes(scope, max_seconds, project_required) VALUES "
        "('recovery_reconcile', 3600, false)"
    )


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM sbam.job_run_grants WHERE revoke_reason='recovery_fenced') THEN "
        "RAISE EXCEPTION 'downgrade refused: recovery_fenced revocations exist'; END IF; END $$"
    )
    op.execute("DELETE FROM sbam.job_system_scopes WHERE scope='recovery_reconcile'")
    op.execute(
        "ALTER TABLE sbam.job_run_grants DROP CONSTRAINT ck_job_run_grants_revoke_reason_valid"
    )
    op.execute(
        "ALTER TABLE sbam.job_run_grants ADD CONSTRAINT ck_job_run_grants_revoke_reason_valid "
        "CHECK (revoke_reason IS NULL OR revoke_reason IN "
        "('cancelled','tenant_suspended','project_archived','origin_user_disabled','session_revoked','lease_expired','erased'))"
    )
