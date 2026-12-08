# ruff: noqa: E501
"""Authentication-invalidation horizon on the central principal (preserves logout-everywhere).

ADR 0050: epoch-only enforcement would let a NEW session family (new sid) carrying a pre-logout,
issuer-verified `auth_time` be admitted, weakening the interim `users.sessions_valid_after`
guarantee that `SessionEnforcer` used. The central authority keeps BOTH mechanisms:

* `global_principals.auth_valid_after` is the authoritative authentication-invalidation horizon.
  `bam_auth.revoke_all_v1` (logout everywhere), `bam_platform.operator_reset_credentials_v1`
  (password/MFA reset) and `operator_disable_principal_v1` advance it to the event instant.
  `admit_session_v1` / `operator_admit_v1` refuse a NEW family whose `auth_time` predates it.
* principal/family epochs still revoke EXISTING admissions as before.

The horizon is monotonic: `guard_auth_horizon` refuses any UPDATE that moves it backward (defence in
depth; the SECURITY DEFINER writers already use `greatest(auth_valid_after, clock_timestamp())`).
The functions themselves live in `db/auth_write_sql.py` / `db/platform_authority_sql.py` and are
installed by `tenancy.provisioning`; this migration only owns the column and the guard.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0105_auth_invalidation_horizon"
down_revision: str | Sequence[str] | None = "0104_central_authority_cutover"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE sbam.global_principals "
        "ADD COLUMN auth_valid_after timestamptz NOT NULL DEFAULT to_timestamp(0)"
    )
    op.execute(
        """
CREATE FUNCTION sbam.guard_auth_horizon() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.auth_valid_after < OLD.auth_valid_after THEN
        RAISE EXCEPTION 'security authority transition refused' USING ERRCODE = 'SBSEC';
    END IF;
    RETURN NEW;
END $$;
"""
    )
    op.execute("REVOKE ALL ON FUNCTION sbam.guard_auth_horizon() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER guard_auth_horizon BEFORE UPDATE ON sbam.global_principals "
        "FOR EACH ROW EXECUTE FUNCTION sbam.guard_auth_horizon()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER guard_auth_horizon ON sbam.global_principals")
    op.execute("DROP FUNCTION sbam.guard_auth_horizon()")
    op.execute("ALTER TABLE sbam.global_principals DROP COLUMN auth_valid_after")
