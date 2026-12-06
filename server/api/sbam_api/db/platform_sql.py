"""Reviewed platform SQL interface for the genuinely cross-tenant background facts (M3/M4).

Three SECURITY DEFINER routines owned by `bam_platform_owner` (NOLOGIN). That owner holds BYPASSRLS
and ONLY these column privileges, because the tenant barrier is FORCEd for every role and the
routines must see more than one tenant. Justification per privilege:

* `upload_reservations(id)`       SELECT: orphan discovery must see reservations of ALL tenants,
                                  otherwise one tenant's staged upload looks orphaned in another's.
* `audit_log(entity_type,entity_id,at)` SELECT + `audit_log` INSERT: the Keycloak event import
                                  de-duplicates against, and appends to, the audit trail (platform
                                  rows have a NULL tenant by design).
* `users(keycloak_sub,tenant_id,id,portal_roles,status,deleted_at)` SELECT and
  `tenants(id,name,status)` SELECT: an identity-provider event is attributed to the tenant of the
                                  user it concerns ONLY when the account has exactly one tenant
                                  (`sole_tenant_of_sub`); and `workspaces_for_subject_v1` lists the
                                  candidate memberships of ONE verified subject (ACTIVE users in
                                  ACTIVE tenants only, never INVITED; up to 51 rows so the caller
                                  REFUSES an overflow, never a truncated list; metadata only, never an
                                  authorization decision: a selection is re-read under the tenant
                                  principal's own barrier).

Every routine: fixed `search_path`, schema-qualified objects, PUBLIC execute revoked, argument shape
and size validated, bounded batch, returns only what the caller needs, no dynamic SQL, no relation
or tenant argument. EXECUTE goes only to the dedicated platform-job LOGIN (never to a tenant
principal). Nothing here installs itself: `platform_ddl()` is a maintenance recipe.
"""

OWNER = "bam_platform_owner"
JOB_LOGIN_COMMENT = "bam_platform_job"  # the only LOGIN that may EXECUTE (named by provisioning)
MAX_IDS = 500
MAX_EVENTS = 200

SIGNATURES = (
    "bam_platform.known_upload_ids_v1(uuid[])",
    "bam_platform.last_audit_written_v1(text)",
    "bam_platform.import_audit_events_v1(text,jsonb,jsonb)",
)

ROUTINES_SQL = r"""
CREATE FUNCTION bam_platform.known_upload_ids_v1(p_ids uuid[])
RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF p_ids IS NULL OR cardinality(p_ids) > 500 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 RETURN QUERY SELECT r.id FROM sbam.upload_reservations r WHERE r.id = ANY(p_ids);
END $$;

CREATE FUNCTION bam_platform.last_audit_written_v1(p_entity text)
RETURNS timestamptz LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
DECLARE newest timestamptz;
BEGIN
 IF p_entity IS NULL OR p_entity !~ '^[a-z][a-z0-9_]{0,63}$' THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 SELECT max(a.at) INTO newest FROM sbam.audit_log a WHERE a.entity_type=p_entity;
 RETURN newest;
END $$;

CREATE FUNCTION bam_platform.sole_tenant_of_sub(p_sub text)
RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
 SELECT CASE WHEN count(DISTINCT u.tenant_id)=1 THEN min(u.tenant_id::text)::uuid END
 FROM sbam.users u WHERE u.keycloak_sub=p_sub AND u.tenant_id IS NOT NULL
$$;

CREATE FUNCTION bam_platform.workspaces_for_subject_v1(p_sub text)
RETURNS TABLE(tenant_id uuid, tenant_name text, user_id uuid, portal_roles text[], status text)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF p_sub IS NULL OR length(p_sub) NOT BETWEEN 1 AND 64 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 RETURN QUERY
  SELECT u.tenant_id, t.name::text, u.id, u.portal_roles::text[], u.status::text
  FROM sbam.users u JOIN sbam.tenants t ON t.id=u.tenant_id
  WHERE u.keycloak_sub=p_sub AND u.deleted_at IS NULL AND u.tenant_id IS NOT NULL
    AND u.status='ACTIVE' AND t.status='ACTIVE'
  ORDER BY t.name, u.tenant_id LIMIT 51;  -- row 51 = overflow marker (caller refuses)
END $$;

CREATE FUNCTION bam_platform.import_audit_events_v1(p_entity text,p_rows jsonb,p_summary jsonb)
RETURNS SETOF text LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
DECLARE item jsonb; sub_actor text; sub_about text; tenant uuid; written text;
BEGIN
 IF p_entity IS NULL OR p_entity !~ '^[a-z][a-z0-9_]{0,63}$'
  OR p_rows IS NULL OR jsonb_typeof(p_rows) <> 'array' OR jsonb_array_length(p_rows) > 200
  OR (p_summary IS NOT NULL AND jsonb_typeof(p_summary) <> 'object') THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 FOR item IN SELECT * FROM jsonb_array_elements(p_rows) LOOP
  IF jsonb_typeof(item) <> 'object'
   OR length(coalesce(item->>'event_id','')) NOT BETWEEN 1 AND 255
   OR length(coalesce(item->>'actor_id','')) NOT BETWEEN 1 AND 255
   OR length(coalesce(item->>'action','')) NOT BETWEEN 1 AND 100
   OR length(coalesce(item->>'correlation_id','')) NOT BETWEEN 1 AND 64 THEN
   RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
  END IF;
  IF EXISTS(SELECT 1 FROM sbam.audit_log a
            WHERE a.entity_type=p_entity AND a.entity_id=item->>'event_id') THEN
   CONTINUE;
  END IF;
  tenant := NULL;
  sub_about := nullif(item->>'about_sub','');
  sub_actor := nullif(item->>'actor_sub','');
  IF sub_about IS NOT NULL THEN
   tenant := bam_platform.sole_tenant_of_sub(sub_about);
  END IF;
  IF tenant IS NULL AND sub_actor IS NOT NULL THEN
   tenant := bam_platform.sole_tenant_of_sub(sub_actor);
  END IF;
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,
   correlation_id,at)
  VALUES(gen_random_uuid(),tenant,item->>'actor_id',item->>'action',p_entity,
   item->>'event_id',item->'after',item->>'correlation_id',clock_timestamp());
  written := item->>'event_id';
  RETURN NEXT written;
 END LOOP;
 IF p_summary IS NOT NULL AND coalesce((p_summary->>'suppressed')::int,0) > 0 THEN
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,
   correlation_id,at)
  VALUES(gen_random_uuid(),NULL,'SYSTEM',coalesce(p_summary->>'action','KEYCLOAK_EVENTS_SUPPRESSED'),
   p_entity,gen_random_uuid()::text,p_summary-'action',
   coalesce(nullif(p_summary->>'correlation_id',''),'platform'),clock_timestamp());
 END IF;
END $$;
"""

WORKSPACE_SIGNATURES = ("bam_platform.workspaces_for_subject_v1(text)",)
_INTERNAL = ("bam_platform.sole_tenant_of_sub(text)",)  # called only by the owner's routines
_ALL = (*SIGNATURES, *WORKSPACE_SIGNATURES, *_INTERNAL)

_OWNERSHIP = tuple(f"ALTER FUNCTION {signature} OWNER TO {OWNER}" for signature in _ALL) + tuple(
    f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC" for signature in _ALL
)


def platform_ddl() -> tuple[str, ...]:
    """Maintenance recipe: schema, owner privileges, routines, PUBLIC revoked. No caller grants."""
    return (
        f"CREATE SCHEMA bam_platform AUTHORIZATION {OWNER}",
        "REVOKE ALL ON SCHEMA bam_platform FROM PUBLIC",
        f"ALTER DEFAULT PRIVILEGES FOR ROLE {OWNER} REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC",
        f"GRANT USAGE ON SCHEMA sbam TO {OWNER}",
        f"GRANT SELECT(id) ON sbam.upload_reservations TO {OWNER}",
        f"GRANT SELECT(entity_type,entity_id,at),INSERT ON sbam.audit_log TO {OWNER}",
        f"GRANT SELECT(keycloak_sub,tenant_id,id,portal_roles,status,deleted_at) "
        f"ON sbam.users TO {OWNER}",
        f"GRANT SELECT(id,name,status) ON sbam.tenants TO {OWNER}",
        ROUTINES_SQL,
        *_OWNERSHIP,
    )


def execute_grants(login: str, signatures: tuple[str, ...] = SIGNATURES) -> tuple[str, ...]:
    """The exact reviewed caller allowlist for ONE dedicated LOGIN: the platform-job LOGIN gets the
    job routines, the workspace-resolution LOGIN gets `WORKSPACE_SIGNATURES` and nothing else."""
    return (
        f"GRANT USAGE ON SCHEMA bam_platform TO {login}",
        *(f"GRANT EXECUTE ON FUNCTION {signature} TO {login}" for signature in signatures),
    )
