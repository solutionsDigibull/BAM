"""Remove the legacy GUC-based row-level-security policy (0079) and its bypass setting.

`account_approvals` and `identity_provisioning_operations` were protected by a permissive policy
that trusted two caller-set settings (`app.tenant_id`, `app.rls_bypass`) and was never FORCEd. The
target architecture replaces it: the fixed-LOGIN restrictive barrier (`bam_fixed_scope`, installed
with the fixed-identity policy by `tenancy.provisioning.install_barriers`) is the only tenant
boundary and no policy reads a settable GUC. All nine background jobs now run without the bypass
(tenant JOB principals or the reviewed platform routines) and `db/tenant_guc.py` is gone.

* Upgrade: drops the `identity_scope` policy. With a fixed barrier installed it adds the positive
  fixed-identity entry (a restrictive-only table would deny everyone) and keeps ENABLE+FORCE; a
  development/test database without the barrier has row security DISABLED on the two tables, as on
  every other table.
* Downgrade: recreates the 0079 policy and ENABLEs (not FORCEs) row security, as 0079 left it. It is
  refused while a fixed barrier is installed: restoring a GUC-trusting policy is a security
  downgrade that needs its own review.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0096_remove_guc_rls_policy"
down_revision: str | Sequence[str] | None = "0095_merge_sow_verification"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("account_approvals", "identity_provisioning_operations")


def upgrade() -> None:
    bind = op.get_bind()
    for table in TABLES:
        bind.execute(sa.text(f"ALTER TABLE sbam.{table} NO FORCE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"DROP POLICY IF EXISTS identity_scope ON sbam.{table}"))
        installed = bind.scalar(
            sa.text(
                "SELECT EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=CAST(:t AS regclass) "
                "AND p.polname='bam_fixed_scope')"
            ),
            {"t": f"sbam.{table}"},
        )
        if not installed:  # no fixed barrier: development/test database, no row security here
            bind.execute(sa.text(f"ALTER TABLE sbam.{table} DISABLE ROW LEVEL SECURITY"))
        else:
            # Keep the barrier's enable+force. The dropped permissive policy is replaced by the
            # positive fixed-identity entry (as `install_fixed_tenant_policy` creates it): without a
            # permissive policy a restrictive-only table would deny every principal.
            has_identity = bind.scalar(
                sa.text(
                    "SELECT EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=CAST(:t AS regclass) "
                    "AND p.polname='bam_fixed_identity')"
                ),
                {"t": f"sbam.{table}"},
            )
            if not has_identity:
                bind.execute(
                    sa.text(
                        f"CREATE POLICY bam_fixed_identity ON sbam.{table} AS PERMISSIVE FOR ALL "  # noqa: S608 - fixed table names
                        "TO PUBLIC USING (EXISTS(SELECT 1 FROM bam_guard.tenant_binding())) "
                        "WITH CHECK (EXISTS(SELECT 1 FROM bam_guard.tenant_binding()))"
                    )
                )
            bind.execute(sa.text(f"ALTER TABLE sbam.{table} FORCE ROW LEVEL SECURITY"))


def downgrade() -> None:
    bind = op.get_bind()
    for table in TABLES:
        if bind.scalar(
            sa.text(
                "SELECT EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=CAST(:t AS regclass) "
                "AND p.polname='bam_fixed_scope')"
            ),
            {"t": f"sbam.{table}"},
        ):
            raise RuntimeError("fixed tenant barrier installed: refusing to restore GUC policy")
    for table in TABLES:
        bind.execute(sa.text(f"ALTER TABLE sbam.{table} ENABLE ROW LEVEL SECURITY"))
        bind.execute(
            sa.text(f"""CREATE POLICY identity_scope ON sbam.{table} USING (
                current_setting('app.rls_bypass', true) = 'on' OR
                tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            ) WITH CHECK (
                current_setting('app.rls_bypass', true) = 'on' OR
                tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            )""")
        )
