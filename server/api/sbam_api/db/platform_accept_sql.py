"""Anonymous invitation accept under fixed-LOGIN routing (Group 2):
`bam_platform.accept_invitation_v1`.

The accept request carries only a one-time token, so the tenant is unknown until the token is
looked up; no tenant-routed principal can serve it. This reviewed SECURITY DEFINER routine (owner
`bam_platform_owner`, fixed search_path, PUBLIC revoked, EXECUTE to ONE dedicated LOGIN) does the
whole single-use accept atomically: PENDING -> ACCEPTED only for a live, non-membership token (the
404 for every other case is the caller's, so nothing here distinguishes
unknown/expired/consumed/revoked), the invited users-mirror row of that tenant becomes ACTIVE, and
one tenant audit row is written. An expired PENDING row hit by its own token is flipped to EXPIRED
with an audit row, exactly like the tenant-scoped path. Returns the accepted invitation (id,
tenant, roles) or no row.

Note: the users-mirror UPDATE may affect 0 rows. The invite guarantees the INVITED mirror row and
accept is single-use (a re-accept finds no PENDING row and returns before that UPDATE), so 0 rows
is only a deleted-row edge for drift reconciliation, not an accept defect. The token hash (sha256
hex) is the only input.
"""

from sbam_api.db.platform_sql import OWNER

ACCEPT_SIGNATURE = "bam_platform.accept_invitation_v1(text,timestamptz)"
ACCEPT_SIGNATURES = (ACCEPT_SIGNATURE,)

ROUTINES_SQL = r"""
CREATE FUNCTION bam_platform.accept_invitation_v1(p_token_hash text, p_now timestamptz)
RETURNS TABLE(invitation_id uuid, tenant_id uuid, roles text[])
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r record;
BEGIN
 IF p_token_hash IS NULL OR p_token_hash !~ '^[0-9a-f]{64}$' OR p_now IS NULL THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 SELECT i.id, i.tenant_id, i.email, i.roles INTO r
  FROM sbam.invitations i
  WHERE i.token_hash = p_token_hash AND i.membership = false AND i.deleted_at IS NULL
    AND i.state = 'PENDING' FOR UPDATE;
 IF NOT FOUND THEN RETURN; END IF;
 IF r.id IS NOT NULL AND EXISTS (SELECT 1 FROM sbam.invitations x WHERE x.id=r.id AND x.expires_at <= p_now) THEN
  UPDATE sbam.invitations SET state='EXPIRED', updated_at=p_now, row_version=row_version+1 WHERE id=r.id;
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at)
   VALUES(gen_random_uuid(),r.tenant_id,'system','INVITATION_EXPIRED','invitation',r.id::text,
    '{"state":"EXPIRED"}'::jsonb,'platform-accept',clock_timestamp());
  RETURN;
 END IF;
 -- Tenant email-domain policy, re-checked at FINAL activation (not only at invite time). An ineligible
 -- address is left PENDING (an admin can revoke it) and gets the same no-row answer as any refusal.
 IF NOT bam_platform.email_policy_eligible_v1(r.tenant_id, r.email) THEN RETURN; END IF;
 UPDATE sbam.invitations SET state='ACCEPTED', accepted_at=p_now, updated_at=p_now, row_version=row_version+1
  WHERE id=r.id;
 UPDATE sbam.users u SET status='ACTIVE', updated_at=p_now, row_version=u.row_version+1
  WHERE u.tenant_id=r.tenant_id AND lower(u.email)=lower(r.email) AND u.status='INVITED';
 INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at)
  VALUES(gen_random_uuid(),r.tenant_id,'invitee:'||r.id::text,'INVITATION_ACCEPTED','invitation',r.id::text,
   jsonb_build_object('email',r.email,'roles',to_jsonb(r.roles)),'platform-accept',clock_timestamp());
 invitation_id := r.id; tenant_id := r.tenant_id; roles := r.roles;
 RETURN NEXT;
END $$;
"""  # noqa: E501 - reviewed routine source, digest-pinned (routine_registry); never rewrap

_OWNERSHIP = tuple(f"ALTER FUNCTION {s} OWNER TO {OWNER}" for s in ACCEPT_SIGNATURES) + tuple(
    f"REVOKE ALL ON FUNCTION {s} FROM PUBLIC" for s in ACCEPT_SIGNATURES
)


def accept_ddl() -> tuple[str, ...]:
    """Maintenance recipe, run after `platform_ddl()`: the owner's column privileges, routine, no
    PUBLIC."""
    return (
        f"GRANT SELECT(id,tenant_id,email,roles,membership,state,"
        f"token_hash,expires_at,deleted_at,row_version),"
        f"UPDATE(state,accepted_at,updated_at,row_version) ON sbam.invitations TO {OWNER}",
        f"GRANT SELECT(tenant_id,email,status,row_version),UPDATE(status,updated_at,row_version) "
        f"ON sbam.users TO {OWNER}",
        f"GRANT INSERT ON sbam.audit_log TO {OWNER}",
        ROUTINES_SQL,
        *_OWNERSHIP,
    )
