"""Reviewed platform SQL for the run-mirror reconciler (E1.7), under fixed-LOGIN routing.

One more SECURITY DEFINER routine in the `bam_platform` schema, same owner and caller rules as
`platform_sql.py` (fixed search_path, schema-qualified, PUBLIC revoked, bounded batch, no dynamic
SQL, EXECUTE only for the dedicated platform-job LOGIN). It exists because `reconcile()`'s stale-row
listing is a genuinely cross-tenant read by design -- RUNNING rows of every tenant, oldest first, so
one coherent batch gets repaired per pass -- not a per-tenant sweep like `start_orphans` and its
siblings in `workers/sbam_workers/mirror.py` (those use `run_per_tenant_scoped`; this listing can't,
without restructuring it into N per-tenant queries re-merged and re-truncated to the same global
oldest-first order, which the existing JOB-principal path was never built for anyway: it has no
cross-tenant session under routing to issue such a query at all).

* `stale_temporal_runs_v1(p_cutoff, p_limit)`: RUNNING rows (not soft-deleted) started before
  `p_cutoff`, oldest id first (an id is a uuid7, so insertion-ordered), capped at `p_limit`. Read
  only; the reconciler's own write (`update_run_mirror`'s `_apply`, already tenant-scoped via the
  caller opening `worker_tenant_scope` per row) is unaffected by this routine.

Owner privilege added, and why: `temporal_runs(id,tenant_id,project_id,temporal_workflow_id,
temporal_run_id,state,current_stage,created_at,deleted_at)` SELECT -- the exact columns the
reconciler's existing `unfinished_runs` query already reads, nothing it doesn't.
"""

from sbam_api.db.platform_sql import OWNER

RECONCILER_SIGNATURES = ("bam_platform.stale_temporal_runs_v1(timestamptz,integer)",)

MAX_BATCH = 500  # generous headroom over the reconciler's own default of 100

ROUTINES_SQL = r"""
CREATE FUNCTION bam_platform.stale_temporal_runs_v1(p_cutoff timestamptz, p_limit integer)
RETURNS TABLE(tenant_id uuid, project_id uuid, temporal_workflow_id text, temporal_run_id text,
 current_stage text)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF p_cutoff IS NULL OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 500 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 RETURN QUERY
  SELECT r.tenant_id, r.project_id, r.temporal_workflow_id::text, r.temporal_run_id::text,
   r.current_stage::text
  FROM sbam.temporal_runs r
  WHERE r.state = 'RUNNING' AND r.deleted_at IS NULL AND r.created_at < p_cutoff
  ORDER BY r.id LIMIT p_limit;
END $$;
"""

_OWNERSHIP = tuple(
    f"ALTER FUNCTION {sig} OWNER TO {OWNER}" for sig in RECONCILER_SIGNATURES
) + tuple(f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC" for sig in RECONCILER_SIGNATURES)


def reconciler_ddl() -> tuple[str, ...]:
    """Maintenance recipe, run after `platform_ddl()`: owner privileges, routine, no PUBLIC."""
    return (
        f"GRANT SELECT(id,tenant_id,project_id,temporal_workflow_id,temporal_run_id,state,"
        f"current_stage,created_at,deleted_at) ON sbam.temporal_runs TO {OWNER}",
        ROUTINES_SQL,
        *_OWNERSHIP,
    )
