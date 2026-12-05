"""Reviewed platform SQL for identity housekeeping under fixed-LOGIN routing (audit R19, ADR 0048).

Two more SECURITY DEFINER routines in the `bam_platform` schema, same owner and caller rules as
`platform_sql.py` (fixed search_path, schema-qualified, PUBLIC revoked, bounded batch, no dynamic
SQL, EXECUTE only for the dedicated platform-job LOGIN). They exist because under routing a JOB
principal may not write tenant-authority tables (`invitations`, `email_outbox`), yet retention is a
genuinely cross-tenant background duty.

* `expire_invitations_v1(p_now, p_limit)`: PENDING invitations past their expiry become EXPIRED,
  one tenant audit row each. Returns how many.
* `purge_email_outbox_v1(p_now, p_delivered_days, p_failed_days, p_limit)`: HARD-deletes ONLY
  - SENT rows whose `sent_at` is older than `p_delivered_days`, and
  - DEAD rows whose `updated_at` is older than `p_failed_days`,
  never a held row (`legal_hold`), never PENDING, SENDING or FAILED (still being delivered or
  retried). One tenant audit row per tenant and state with COUNTS only (no address, no content), so
  the evidence of what retention did outlives the rows. Returns (tenant, state, purged).

Owner privileges added, and why: `invitations(id,tenant_id,state,expires_at,email)` SELECT and
`UPDATE(state)` (expiry only); `email_outbox` SELECT of the retention columns and DELETE (the one
hard-delete, confined by the routine's predicate).
"""

from sbam_api.db.platform_sql import OWNER

HOUSEKEEPING_SIGNATURES = (
    "bam_platform.expire_invitations_v1(timestamptz,integer)",
    "bam_platform.purge_email_outbox_v1(timestamptz,integer,integer,integer)",
)

MIN_DAYS = 1
MAX_BATCH = 5000

ROUTINES_SQL = r"""
CREATE FUNCTION bam_platform.expire_invitations_v1(p_now timestamptz, p_limit integer)
RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
DECLARE n integer := 0; r record;
BEGIN
 IF p_now IS NULL OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 5000 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 FOR r IN
  UPDATE sbam.invitations i SET state='EXPIRED'
  WHERE i.id IN (SELECT x.id FROM sbam.invitations x
                 WHERE x.state='PENDING' AND x.expires_at < p_now
                 ORDER BY x.expires_at LIMIT p_limit FOR UPDATE SKIP LOCKED)
    AND i.state='PENDING'
  RETURNING i.id, i.tenant_id
 LOOP
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,
   correlation_id,at)
  VALUES(gen_random_uuid(),r.tenant_id,'system','INVITATION_EXPIRED','invitation',r.id::text,
   '{"state":"EXPIRED"}'::jsonb,'platform-housekeeping',clock_timestamp());
  n := n + 1;
 END LOOP;
 RETURN n;
END $$;

CREATE FUNCTION bam_platform.purge_email_outbox_v1(
 p_now timestamptz, p_delivered_days integer, p_failed_days integer, p_limit integer)
RETURNS TABLE(tenant_id uuid, state text, purged integer)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
DECLARE g record;
BEGIN
 IF p_now IS NULL OR p_delivered_days IS NULL OR p_failed_days IS NULL OR p_limit IS NULL
  OR p_delivered_days < 1 OR p_failed_days < 1 OR p_limit NOT BETWEEN 1 AND 5000 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 FOR g IN
  WITH doomed AS (
   DELETE FROM sbam.email_outbox o
   WHERE o.id IN (
     SELECT x.id FROM sbam.email_outbox x
     WHERE x.legal_hold = false
       AND ((x.state='SENT' AND x.sent_at < p_now - make_interval(days => p_delivered_days))
         OR (x.state='DEAD' AND x.updated_at < p_now - make_interval(days => p_failed_days)))
     LIMIT p_limit)
    AND o.legal_hold = false
    AND ((o.state='SENT' AND o.sent_at < p_now - make_interval(days => p_delivered_days))
      OR (o.state='DEAD' AND o.updated_at < p_now - make_interval(days => p_failed_days)))
   RETURNING o.tenant_id AS t, o.state AS s)
  SELECT t, s, count(*)::integer AS c FROM doomed GROUP BY t, s
 LOOP
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,
   correlation_id,at)
  VALUES(gen_random_uuid(),g.t,'system','EMAIL_OUTBOX_PURGED','email_outbox',
   gen_random_uuid()::text,
   jsonb_build_object('state',g.s,'purged',g.c,'delivered_days',p_delivered_days,
                      'failed_days',p_failed_days),
   'platform-housekeeping',clock_timestamp());
  tenant_id := g.t; state := g.s; purged := g.c;
  RETURN NEXT;
 END LOOP;
END $$;
"""

_OWNERSHIP = tuple(
    f"ALTER FUNCTION {sig} OWNER TO {OWNER}" for sig in HOUSEKEEPING_SIGNATURES
) + tuple(f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC" for sig in HOUSEKEEPING_SIGNATURES)


def housekeeping_ddl() -> tuple[str, ...]:
    """Maintenance recipe, run after `platform_ddl()`: owner privileges, routines, no PUBLIC."""
    return (
        f"GRANT SELECT(id,tenant_id,state,expires_at),UPDATE(state) "
        f"ON sbam.invitations TO {OWNER}",
        f"GRANT SELECT(id,tenant_id,state,sent_at,updated_at,legal_hold),DELETE "
        f"ON sbam.email_outbox TO {OWNER}",
        ROUTINES_SQL,
        *_OWNERSHIP,
    )
