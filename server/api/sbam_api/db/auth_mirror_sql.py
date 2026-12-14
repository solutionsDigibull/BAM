# ruff: noqa: E501
"""`bam_auth.mirror_login_v1`: the first-request users-mirror on the COMMAND principal (item B, RED-approved).

Contract: `docs/security/users-mirror-login-contract.md` (R1-R5) and `users-mirror-login-ddl-proposal.md`.
Schema `bam_auth`, owner `bam_auth_owner`, SECURITY DEFINER, fixed `search_path=pg_catalog,pg_temp`, PUBLIC revoked,
EXECUTE only to the tenant COMMAND runtime group. The tenant is `bam_auth.caller_tenant_v1()` (the authenticated
`session_user`), NEVER an argument.

* R4 never inserts: no row -> no row returned (the Python caller refuses; membership rows are created by the
  provisioning/invitation joined commands).
* R1 activation is ONE conditional UPDATE: INVITED row, verified mailbox equal to the row's invited address, and an
  eligible state (ACCEPTED invitation, an unexpired PENDING one, or an ACTIVE/COMPLETE provisioning operation of this
  subject). No TOCTOU: the single `FOR NO KEY UPDATE` row lock queues parallel first requests.
* R2 roles are returned only for a row that is ACTIVE after the call; everything else gets `{}`.
* R3 (tightened, RED Q1) the email mirrors only from a VERIFIED mailbox; display name / sid / last login are
  non-authority metadata and mirror unconditionally. One audit row per effect (LOGIN, USER_EMAIL_CHANGED,
  USER_ACTIVATED); the old address stays in the trail.
The owner can UPDATE the mirror columns and `status`; it cannot UPDATE `portal_roles`.
"""

OWNER = "bam_auth_owner"
SQLSTATE = "SBAUT"
MIRROR_SIGNATURE = "bam_auth.mirror_login_v1(text,text,text,text,boolean)"

MIRROR_SQL = r"""
CREATE FUNCTION bam_auth.mirror_login_v1(
 p_subject text, p_email text, p_display_name text, p_sid text, p_email_verified boolean)
RETURNS TABLE(status text, portal_roles text[], activated boolean, logged_in boolean,
              email_changed boolean, old_email text)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; nowts timestamptz; u record; do_mail boolean; do_name boolean;
 did_act boolean := false; did_login boolean := false; did_mail boolean := false; old_mail text;
BEGIN
 IF p_subject IS NULL OR length(p_subject) NOT BETWEEN 1 AND 64
  OR (p_email IS NOT NULL AND length(p_email) > 254)
  OR (p_display_name IS NOT NULL AND length(p_display_name) > 255)
  OR (p_sid IS NOT NULL AND length(p_sid) > 64) OR p_email_verified IS NULL THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 t := bam_auth.caller_tenant_v1(); nowts := clock_timestamp();
 -- R4: never insert. No row (or a deleted one) = no row returned.
 SELECT x.id, x.status, x.email, x.display_name, x.last_session_id INTO u
  FROM sbam.users x WHERE x.tenant_id=t AND x.keycloak_sub=p_subject AND x.deleted_at IS NULL
  FOR NO KEY UPDATE OF x;
 IF NOT FOUND THEN RETURN; END IF;
 IF u.status='DEACTIVATED' THEN  -- no mirror, no activation, no roles
  status := u.status; portal_roles := '{}'; activated := false; logged_in := false;
  email_changed := false; old_email := NULL; RETURN NEXT; RETURN;
 END IF;
 old_mail := u.email;
 do_mail := p_email_verified AND p_email IS NOT NULL AND u.email IS DISTINCT FROM p_email;
 do_name := u.display_name IS DISTINCT FROM p_display_name;
 IF do_mail OR do_name THEN
  UPDATE sbam.users SET email=CASE WHEN do_mail THEN p_email ELSE email END, display_name=p_display_name,
   updated_at=nowts, row_version=row_version+1
   WHERE id=u.id AND tenant_id=t;
  did_mail := do_mail;
 END IF;
 IF p_sid IS NOT NULL AND u.last_session_id IS DISTINCT FROM p_sid THEN
  UPDATE sbam.users SET last_session_id=p_sid, last_login_at=nowts, updated_at=nowts, row_version=row_version+1
   WHERE id=u.id AND tenant_id=t AND last_session_id IS DISTINCT FROM p_sid;
  did_login := FOUND;
 END IF;
 -- R1: verified mailbox == the invited address AND an eligible state, in ONE conditional UPDATE.
 IF u.status='INVITED' THEN
  UPDATE sbam.users x SET status='ACTIVE', updated_at=nowts, row_version=x.row_version+1
   WHERE x.id=u.id AND x.tenant_id=t AND x.status='INVITED' AND x.deleted_at IS NULL
    AND p_email_verified AND p_email IS NOT NULL AND lower(x.email)=lower(p_email)
    AND bam_auth.email_policy_eligible_v1(t, x.email)  -- tenant email-domain policy at FINAL activation
    AND (EXISTS (SELECT 1 FROM sbam.invitations i
                  WHERE i.tenant_id=t AND lower(i.email)=lower(x.email) AND i.deleted_at IS NULL
                   AND (i.state='ACCEPTED' OR (i.state='PENDING' AND i.expires_at > nowts)))
         OR EXISTS (SELECT 1 FROM sbam.identity_provisioning_operations o
                     WHERE o.tenant_id=t AND o.source_kind='INVITATION' AND o.idp_subject=p_subject
                      AND o.checkpoint IN ('ACTIVE','COMPLETE') AND o.deleted_at IS NULL));
  did_act := FOUND;
  IF did_act THEN
   -- single use: the activation spends a PENDING invitation of this address in the SAME statement batch/transaction
   UPDATE sbam.invitations i SET state='ACCEPTED', accepted_at=nowts, updated_at=nowts, row_version=i.row_version+1
    WHERE i.tenant_id=t AND lower(i.email)=lower(p_email) AND i.state='PENDING' AND i.deleted_at IS NULL;
   INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at)
    VALUES(gen_random_uuid(),t,p_subject,'USER_ACTIVATED','user',u.id::text,
     jsonb_build_object('via','first_login','email_verified',true),'mirror-login',nowts);
  END IF;
 END IF;
 IF did_login THEN
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at)
   VALUES(gen_random_uuid(),t,p_subject,'LOGIN','user',u.id::text,
    jsonb_build_object('first_login',false),'mirror-login',nowts);
 END IF;
 IF did_mail THEN
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,before,after,correlation_id,at)
   VALUES(gen_random_uuid(),t,p_subject,'USER_EMAIL_CHANGED','user',u.id::text,
    jsonb_build_object('email',old_mail),jsonb_build_object('email',p_email),'mirror-login',nowts);
 END IF;
 -- R2: roles only for a row that is ACTIVE after this call.
 SELECT x.status, CASE WHEN x.status='ACTIVE' THEN x.portal_roles ELSE '{}'::text[] END
  INTO status, portal_roles FROM sbam.users x WHERE x.id=u.id AND x.tenant_id=t;
 activated := did_act; logged_in := did_login; email_changed := did_mail; old_email := old_mail;
 RETURN NEXT;
END $$;
"""

_OWNERSHIP = (
    f"ALTER FUNCTION {MIRROR_SIGNATURE} OWNER TO {OWNER}",
    f"REVOKE ALL ON FUNCTION {MIRROR_SIGNATURE} FROM PUBLIC",
)


def mirror_ddl() -> tuple[str, ...]:
    """Maintenance recipe (after `authority_ddl`): the owner's column privileges, the routine, no PUBLIC.
    The owner may UPDATE the mirror columns and `status`; NEVER `portal_roles`."""
    return (
        f"GRANT SELECT (email, display_name, portal_roles, last_session_id, updated_at, row_version) "
        f"ON sbam.users TO {OWNER}",
        f"GRANT UPDATE (email, display_name, status, last_session_id, last_login_at, updated_at, row_version) "
        f"ON sbam.users TO {OWNER}",
        f"GRANT SELECT (tenant_id, email, state, expires_at, deleted_at, row_version) ON sbam.invitations TO {OWNER}",
        f"GRANT UPDATE (state, accepted_at, updated_at, row_version) ON sbam.invitations TO {OWNER}",
        f"GRANT SELECT (tenant_id, source_kind, idp_subject, checkpoint, deleted_at) "
        f"ON sbam.identity_provisioning_operations TO {OWNER}",
        MIRROR_SQL,
        *_OWNERSHIP,
    )


def execute_grants(group: str) -> tuple[str, ...]:
    """EXECUTE for the tenant COMMAND runtime group only (the schema USAGE is granted with the authority)."""
    return (
        f"GRANT USAGE ON SCHEMA bam_auth TO {group}",
        f"GRANT EXECUTE ON FUNCTION {MIRROR_SIGNATURE} TO {group}",
    )
