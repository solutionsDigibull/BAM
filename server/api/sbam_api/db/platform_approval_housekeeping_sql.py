# ruff: noqa: E501
"""Retention of unconsumed account approvals (ADR 0050): `bam_platform.purge_account_approvals_v1`.

CANDIDATE for review. Same owner and caller rules as `platform_housekeeping_sql.py` (the precedent: a JOB principal
may not delete tenant-authority rows, so retention is a reviewed platform routine run by the ONE platform-job LOGIN):
SECURITY DEFINER, fixed search_path, PUBLIC revoked, bounded batch, no dynamic SQL.

HARD-deletes ONLY intents that never authorized anything: state PENDING, EXPIRED or LOCKED whose `expires_at` is
older than `p_retain_days` (at least 7). A CONSUMED approval is never deleted here: it is the evidence of a
privileged grant and is referenced by its provisioning operation. One tenant audit row per tenant carries COUNTS only
(never a digest, address or code), so the evidence of what retention did outlives the rows. This keeps the per-actor
budget aggregate (window: one hour) cheap and the table bounded. Returns (tenant, purged)."""

from sbam_api.db.platform_sql import OWNER

APPROVAL_HOUSEKEEPING_SIGNATURE = (
    "bam_platform.purge_account_approvals_v1(timestamptz,integer,integer)"
)
APPROVAL_HOUSEKEEPING_SIGNATURES = (APPROVAL_HOUSEKEEPING_SIGNATURE,)
MIN_DAYS = 7

ROUTINES_SQL = r"""
CREATE FUNCTION bam_platform.purge_account_approvals_v1(p_now timestamptz, p_retain_days integer, p_limit integer)
RETURNS TABLE(tenant_id uuid, purged integer)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE g record;
BEGIN
 IF p_now IS NULL OR p_retain_days IS NULL OR p_limit IS NULL
  OR p_retain_days < 7 OR p_limit NOT BETWEEN 1 AND 5000 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 FOR g IN
  WITH doomed AS (
   DELETE FROM sbam.account_approvals a
   WHERE a.id IN (
     SELECT x.id FROM sbam.account_approvals x
     WHERE x.state IN ('PENDING','EXPIRED','LOCKED')
       AND x.expires_at < p_now - make_interval(days => p_retain_days)
     LIMIT p_limit)
    AND a.state IN ('PENDING','EXPIRED','LOCKED')
    AND a.expires_at < p_now - make_interval(days => p_retain_days)
   RETURNING a.tenant_id AS t)
  SELECT t, count(*)::integer AS c FROM doomed GROUP BY t
 LOOP
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at)
  VALUES(gen_random_uuid(),g.t,'system','ACCOUNT_APPROVAL_PURGED','account_approval',gen_random_uuid()::text,
   jsonb_build_object('purged',g.c,'retain_days',p_retain_days),'platform-housekeeping',clock_timestamp());
  tenant_id := g.t; purged := g.c;
  RETURN NEXT;
 END LOOP;
END $$;
"""

_OWNERSHIP = tuple(
    f"ALTER FUNCTION {s} OWNER TO {OWNER}" for s in APPROVAL_HOUSEKEEPING_SIGNATURES
) + tuple(f"REVOKE ALL ON FUNCTION {s} FROM PUBLIC" for s in APPROVAL_HOUSEKEEPING_SIGNATURES)


def approval_housekeeping_ddl() -> tuple[str, ...]:
    """Maintenance recipe after `platform_ddl()`: the owner's retention columns and DELETE, the routine, no PUBLIC."""
    return (
        f"GRANT SELECT(id,tenant_id,state,expires_at),DELETE ON sbam.account_approvals TO {OWNER}",
        f"GRANT INSERT ON sbam.audit_log TO {OWNER}",
        ROUTINES_SQL,
        *_OWNERSHIP,
    )
