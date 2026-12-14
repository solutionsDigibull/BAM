# ruff: noqa: E501, S608
"""Reviewed routine through which the provisioning executor (a tenant JOB principal) changes the `users` mirror.

CANDIDATE for independent security review; not installed by any runtime path, no worker calls it yet.

Creating or activating a membership is a PRIVILEGE-GRANTING write, so the JOB principal gets NO direct DML on
`users`. It gets EXECUTE on ONE routine that derives everything it writes from durable server state, never from
its arguments: the tenant is the caller's own fixed LOGIN binding (`bam_auth.caller_tenant_v1`), the email and
roles come from the OPERATION's snapshot, and the operation must be exactly the one the caller currently holds:
lease owner AND fence AND an unexpired lease measured on the DATABASE clock. A stale worker, a different tenant's
operation or a replayed fence is refused with SBAUT and changes nothing.

`bam_auth.apply_provisioning_mirror_v1(p_operation uuid, p_action text, p_subject text, p_owner uuid, p_fence int)`
returns the resulting membership status, or 'REPLAY' when the exact result already exists:
  CREATE_INVITED      operation PENDING: insert the INVITED row (id = subject) for the snapshot email with exactly
                      the snapshot roles. An identical row is a REPLAY; ANY other row for that id / email / sub in
                      the tenant is refused (no takeover of an unrelated account).
  ACTIVATE            operation PREPARED, subject = the operation's retained subject: the owned INVITED/ACTIVE row
                      becomes ACTIVE.
  DEACTIVATE_REFUSED  operation PREPARED and the source authority is NO LONGER current (checked here, not claimed by
                      the caller): the owned row becomes DEACTIVATED, queued for the IdP-sync relay, audited.
Only the INVITATION source and exactly the role set ['sbam-fde'] are accepted: an APPROVAL source (sbam-admin)
needs its own reviewed extension. The source authority re-checked on every call: tenant ACTIVE with an
organization, invitation ACCEPTED for exactly this email/roles/creator, creator an ACTIVE `sbam-admin` of the
tenant whose subject is the operation's `created_by`.

Lock order: operation row, then users row. Admin role paths lock tenant then users; nothing takes users then
operation, so no cycle. One audit row per effect, in the same transaction, never carrying credentials.
"""

from sbam_api.db.auth_job_sql import OWNER

MIRROR_SIGNATURE = "bam_auth.apply_provisioning_mirror_v1(uuid,text,text,uuid,integer)"
AUTHORIZE_SIGNATURE = "bam_auth.apply_provisioning_authorize_v1(uuid,uuid,integer)"
SOURCE_OK_SIGNATURE = "bam_auth.provisioning_source_ok_v1(uuid,uuid)"
MIRROR_SIGNATURES = (MIRROR_SIGNATURE, AUTHORIZE_SIGNATURE)  # EXECUTE for the JOB group
APPROVAL_OK_SIGNATURE = "bam_auth.provisioning_approval_ok_v1(uuid,uuid)"
APPROVAL_MIRROR_SIGNATURE = "bam_auth.apply_approval_mirror_v1(uuid,text,text,uuid)"
# callable by nobody but the definers that use them
INTERNAL = (SOURCE_OK_SIGNATURE, APPROVAL_OK_SIGNATURE, APPROVAL_MIRROR_SIGNATURE)

_REFUSE = "RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'"

ROUTINES_SQL = rf"""
CREATE FUNCTION bam_auth.provisioning_source_ok_v1(p_operation uuid, p_tenant uuid)
RETURNS boolean LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE op sbam.identity_provisioning_operations%ROWTYPE; src sbam.invitations%ROWTYPE; mail text;
BEGIN
 SELECT * INTO op FROM sbam.identity_provisioning_operations o WHERE o.id = p_operation AND o.tenant_id = p_tenant AND o.deleted_at IS NULL;
 IF FOUND AND op.source_kind = 'APPROVAL' THEN RETURN bam_auth.provisioning_approval_ok_v1(p_operation, p_tenant); END IF;
 IF NOT FOUND OR op.source_kind <> 'INVITATION' THEN RETURN false; END IF;
 mail := lower((op.request_snapshot::jsonb)->>'email');
 IF mail IS NULL OR (op.request_snapshot::jsonb)->'roles' IS DISTINCT FROM '["sbam-fde"]'::jsonb THEN RETURN false; END IF;
 SELECT * INTO src FROM sbam.invitations i WHERE i.id = op.source_id AND i.tenant_id = p_tenant AND i.deleted_at IS NULL;
 RETURN FOUND AND src.state = 'ACCEPTED' AND src.accepted_at IS NOT NULL AND src.membership = false
  AND lower(src.email) = mail AND src.roles = ARRAY['sbam-fde']::varchar[] AND src.created_by = op.created_by
  AND EXISTS (SELECT 1 FROM sbam.tenants x WHERE x.id = p_tenant AND x.status = 'ACTIVE' AND x.keycloak_org_id IS NOT NULL)
  AND EXISTS (SELECT 1 FROM sbam.users a WHERE a.tenant_id = p_tenant AND a.id::text = op.created_by AND a.keycloak_sub = op.created_by
              AND a.status = 'ACTIVE' AND a.deleted_at IS NULL AND 'sbam-admin' = ANY(a.portal_roles))
  AND bam_auth.email_policy_eligible_v1(p_tenant, mail);  -- tenant email-domain policy, re-checked at every step
END $$;

CREATE FUNCTION bam_auth.provisioning_approval_ok_v1(p_operation uuid, p_tenant uuid)
RETURNS boolean LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE op sbam.identity_provisioning_operations%ROWTYPE; snap jsonb; purpose text; mail text; target uuid;
 a_state text; a_actor uuid; a_snap jsonb; inv sbam.invitations%ROWTYPE; tgt_ok boolean;
BEGIN
 SELECT * INTO op FROM sbam.identity_provisioning_operations o WHERE o.id = p_operation AND o.tenant_id = p_tenant AND o.deleted_at IS NULL;
 IF NOT FOUND OR op.source_kind <> 'APPROVAL' THEN RETURN false; END IF;
 snap := op.request_snapshot::jsonb;
 purpose := snap->>'purpose'; mail := lower(snap->>'target_email');
 -- the ONLY role this path can ever grant is the literal 'sbam-admin'; a snapshot naming anything else is refused
 IF mail IS NULL OR purpose NOT IN ('CREATE','PROMOTE') OR snap->>'target_role' IS DISTINCT FROM 'sbam-admin'
  OR snap->>'tenant_id' IS DISTINCT FROM p_tenant::text THEN RETURN false; END IF;
 SELECT a.state, a.actor_id, a.request_snapshot::jsonb INTO a_state, a_actor, a_snap
  FROM sbam.account_approvals a WHERE a.id = op.source_id AND a.tenant_id = p_tenant;
 IF NOT FOUND OR a_state <> 'CONSUMED' OR a_actor::text IS DISTINCT FROM op.created_by OR a_snap IS DISTINCT FROM snap THEN RETURN false; END IF;
 IF NOT EXISTS (SELECT 1 FROM sbam.tenants x WHERE x.id = p_tenant AND x.status = 'ACTIVE' AND x.keycloak_org_id IS NOT NULL)
  OR NOT EXISTS (SELECT 1 FROM sbam.users u WHERE u.tenant_id = p_tenant AND u.id::text = op.created_by AND u.keycloak_sub = op.created_by
                 AND u.status = 'ACTIVE' AND u.deleted_at IS NULL AND 'sbam-admin' = ANY(u.portal_roles)) THEN RETURN false; END IF;
 IF purpose = 'CREATE' THEN
  IF snap->>'target_user_id' IS NOT NULL THEN RETURN false; END IF;
  -- the target's OWN mailbox-proof invitation: operation-owned (deterministic id), mailbox proof only
  SELECT * INTO inv FROM sbam.invitations i WHERE i.id = md5('approval-invitation:' || op.source_id::text)::uuid AND i.tenant_id = p_tenant AND i.deleted_at IS NULL;
  RETURN FOUND AND inv.state = 'ACCEPTED' AND inv.accepted_at IS NOT NULL AND inv.membership = false
   AND lower(inv.email) = mail AND inv.roles = ARRAY['sbam-admin']::varchar[] AND inv.created_by = op.created_by
   AND bam_auth.email_policy_eligible_v1(p_tenant, mail);
 END IF;
 target := (snap->>'target_user_id')::uuid;
 IF target IS NULL THEN RETURN false; END IF;
 SELECT EXISTS (SELECT 1 FROM sbam.users u WHERE u.tenant_id = p_tenant AND u.id = target AND lower(u.email) = mail
                AND u.deleted_at IS NULL AND u.status = 'ACTIVE') INTO tgt_ok;
 RETURN tgt_ok AND bam_auth.email_policy_eligible_v1(p_tenant, mail);
END $$;

CREATE FUNCTION bam_auth.apply_provisioning_authorize_v1(p_operation uuid, p_owner uuid, p_fence integer)
RETURNS text LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; nowts timestamptz := clock_timestamp(); op sbam.identity_provisioning_operations%ROWTYPE;
BEGIN
 IF p_operation IS NULL OR p_owner IS NULL OR p_fence IS NULL OR p_fence < 1 THEN {_REFUSE}; END IF;
 t := bam_auth.caller_tenant_v1();
 SELECT * INTO op FROM sbam.identity_provisioning_operations o WHERE o.id = p_operation AND o.tenant_id = t AND o.deleted_at IS NULL;
 IF NOT FOUND OR op.lease_owner IS DISTINCT FROM p_owner OR op.lease_fence <> p_fence
  OR op.lease_until IS NULL OR op.lease_until <= nowts OR op.source_kind NOT IN ('INVITATION','APPROVAL')
  OR op.state NOT IN ('PENDING','PREPARED','ACTIVE') THEN
  {_REFUSE};
 END IF;
 -- the pre-provider gate: 'REVOKED' means the SERVER sees the source authority gone; any fault is SBAUT
 RETURN CASE WHEN bam_auth.provisioning_source_ok_v1(op.id, t) THEN 'OK' ELSE 'REVOKED' END;
END $$;

CREATE FUNCTION bam_auth.apply_approval_mirror_v1(p_operation uuid, p_action text, p_subject text, p_tenant uuid)
RETURNS text LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
 t uuid := p_tenant; nowts timestamptz := clock_timestamp(); op sbam.identity_provisioning_operations%ROWTYPE;
 usr sbam.users%ROWTYPE; snap jsonb; purpose text; mail text; sub uuid; authority_ok boolean; target uuid;
BEGIN
 -- called only by apply_provisioning_mirror_v1, AFTER it proved the lease and locked the operation row
 SELECT * INTO op FROM sbam.identity_provisioning_operations o WHERE o.id = p_operation AND o.tenant_id = t AND o.deleted_at IS NULL;
 IF NOT FOUND OR op.source_kind <> 'APPROVAL' THEN {_REFUSE}; END IF;
 sub := p_subject::uuid;
 snap := op.request_snapshot::jsonb; purpose := snap->>'purpose'; mail := lower(snap->>'target_email');
 IF mail IS NULL OR purpose NOT IN ('CREATE','PROMOTE') OR snap->>'target_role' IS DISTINCT FROM 'sbam-admin' THEN {_REFUSE}; END IF;
 IF (purpose = 'CREATE' AND p_action IN ('VERIFY_PROMOTE','PROMOTE')) OR (purpose = 'PROMOTE' AND p_action IN ('CREATE_INVITED','ACTIVATE')) THEN {_REFUSE}; END IF;
 IF op.state = 'PENDING' AND p_action NOT IN ('CREATE_INVITED','VERIFY_PROMOTE') THEN {_REFUSE}; END IF;
 IF op.state = 'PREPARED' AND (p_action IN ('CREATE_INVITED','VERIFY_PROMOTE') OR op.idp_subject IS DISTINCT FROM p_subject) THEN {_REFUSE}; END IF;
 IF op.state NOT IN ('PENDING','PREPARED') THEN {_REFUSE}; END IF;
 authority_ok := bam_auth.provisioning_approval_ok_v1(op.id, t);
 IF p_action = 'DEACTIVATE_REFUSED' THEN
  IF authority_ok THEN {_REFUSE}; END IF;  -- the caller cannot assert a refusal the server does not see
  IF purpose = 'PROMOTE' THEN RETURN 'NOOP'; END IF;  -- a promotion owns no account to deactivate
 ELSIF NOT authority_ok THEN
  {_REFUSE};
 END IF;

 IF purpose = 'PROMOTE' THEN
  target := (snap->>'target_user_id')::uuid;
  SELECT * INTO usr FROM sbam.users u WHERE u.tenant_id = t AND u.id = target FOR UPDATE;
  IF NOT FOUND OR usr.keycloak_sub <> p_subject OR lower(usr.email) <> mail OR usr.deleted_at IS NOT NULL OR usr.status <> 'ACTIVE' THEN {_REFUSE}; END IF;
  IF p_action = 'VERIFY_PROMOTE' THEN
   RETURN CASE WHEN 'sbam-admin' = ANY(usr.portal_roles) THEN 'REPLAY' ELSE 'VERIFIED' END;
  END IF;
  IF 'sbam-admin' = ANY(usr.portal_roles) THEN RETURN 'REPLAY'; END IF;
  UPDATE sbam.users SET portal_roles = array_append(portal_roles, 'sbam-admin'::varchar), updated_at=nowts, row_version=row_version+1,
    idp_synced_roles = CASE WHEN idp_sync_pending_at IS NULL THEN portal_roles ELSE idp_synced_roles END,
    idp_sync_pending_at = COALESCE(idp_sync_pending_at, nowts)
   WHERE id = usr.id;
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at)
   VALUES(gen_random_uuid(),t,'system','PROVISIONING_ROLE_GRANTED','user',usr.id::text,
    jsonb_build_object('operation_id',op.id,'role','sbam-admin'),'provisioning:'||op.id::text,nowts);
  RETURN 'PROMOTED';
 END IF;

 SELECT * INTO usr FROM sbam.users u WHERE u.tenant_id = t AND (u.id = sub OR u.keycloak_sub = p_subject OR lower(u.email) = mail) FOR UPDATE;
 IF FOUND AND (usr.id <> sub OR usr.keycloak_sub <> p_subject OR lower(usr.email) <> mail OR usr.created_by IS DISTINCT FROM op.created_by
   OR usr.portal_roles <> ARRAY['sbam-admin']::varchar[] OR usr.deleted_at IS NOT NULL) THEN
  {_REFUSE};  -- an unrelated account is never adopted, activated or deactivated
 END IF;
 IF EXISTS (SELECT 1 FROM sbam.users u WHERE u.tenant_id = t AND u.id <> COALESCE(usr.id, sub)
            AND (u.keycloak_sub = p_subject OR lower(u.email) = mail)) THEN {_REFUSE}; END IF;
 IF p_action = 'CREATE_INVITED' THEN
  IF FOUND THEN
   IF usr.status NOT IN ('INVITED','ACTIVE') THEN {_REFUSE}; END IF;
   RETURN 'REPLAY';
  END IF;
  INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,created_by,created_at,updated_at,row_version)
   VALUES(sub,t,p_subject,mail,ARRAY['sbam-admin']::varchar[],'INVITED',op.created_by,nowts,nowts,1);
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at)
   VALUES(gen_random_uuid(),t,'system','PROVISIONING_MIRROR_CREATED','user',sub::text,
    jsonb_build_object('operation_id',op.id,'roles',jsonb_build_array('sbam-admin')),'provisioning:'||op.id::text,nowts);
  RETURN 'INVITED';
 END IF;
 IF NOT FOUND THEN {_REFUSE}; END IF;
 IF p_action = 'ACTIVATE' THEN
  IF usr.status = 'ACTIVE' THEN RETURN 'REPLAY'; END IF;
  IF usr.status <> 'INVITED' OR usr.idp_sync_pending_at IS NOT NULL THEN {_REFUSE}; END IF;
  UPDATE sbam.users SET status='ACTIVE', updated_at=nowts, row_version=row_version+1 WHERE id = usr.id;
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at)
   VALUES(gen_random_uuid(),t,'system','PROVISIONING_MIRROR_ACTIVATED','user',usr.id::text,
    jsonb_build_object('operation_id',op.id),'provisioning:'||op.id::text,nowts);
  RETURN 'ACTIVE';
 END IF;
 IF usr.status = 'DEACTIVATED' THEN RETURN 'REPLAY'; END IF;
 UPDATE sbam.users SET status='DEACTIVATED', updated_at=nowts, row_version=row_version+1,
   idp_synced_roles = CASE WHEN idp_sync_pending_at IS NULL THEN portal_roles ELSE idp_synced_roles END,
   idp_sync_pending_at = COALESCE(idp_sync_pending_at, nowts)
  WHERE id = usr.id;
 INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,before,after,correlation_id,at)
  VALUES(gen_random_uuid(),t,'system','USER_DEACTIVATED','user',usr.id::text,jsonb_build_object('status',usr.status),
   jsonb_build_object('status','DEACTIVATED','reason','PROVISIONING_REFUSED'),'provisioning:'||op.id::text,nowts);
 RETURN 'DEACTIVATED';
END $$;

CREATE FUNCTION bam_auth.apply_provisioning_mirror_v1(
 p_operation uuid, p_action text, p_subject text, p_owner uuid, p_fence integer)
RETURNS text LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
 t uuid; nowts timestamptz := clock_timestamp(); op sbam.identity_provisioning_operations%ROWTYPE;
 usr sbam.users%ROWTYPE; mail text; sub uuid; authority_ok boolean;
BEGIN
 IF p_operation IS NULL OR p_owner IS NULL OR p_fence IS NULL OR p_fence < 1
  OR p_action IS NULL OR p_action NOT IN ('CREATE_INVITED','ACTIVATE','DEACTIVATE_REFUSED','VERIFY_PROMOTE','PROMOTE')
  OR p_subject IS NULL OR p_subject !~ '^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}$' THEN
  {_REFUSE};
 END IF;
 sub := p_subject::uuid;
 t := bam_auth.caller_tenant_v1();
 SELECT * INTO op FROM sbam.identity_provisioning_operations o
  WHERE o.id = p_operation AND o.tenant_id = t AND o.deleted_at IS NULL FOR UPDATE;
 IF NOT FOUND OR op.lease_owner IS DISTINCT FROM p_owner OR op.lease_fence <> p_fence
  OR op.lease_until IS NULL OR op.lease_until <= nowts OR op.source_kind NOT IN ('INVITATION','APPROVAL') THEN
  {_REFUSE};
 END IF;
 IF op.source_kind = 'APPROVAL' THEN RETURN bam_auth.apply_approval_mirror_v1(op.id, p_action, p_subject, t); END IF;
 IF p_action IN ('VERIFY_PROMOTE','PROMOTE') THEN {_REFUSE}; END IF;  -- promotion belongs to an APPROVAL operation only
 mail := lower((op.request_snapshot::jsonb)->>'email');
 IF mail IS NULL OR (op.request_snapshot::jsonb)->'roles' IS DISTINCT FROM '["sbam-fde"]'::jsonb THEN {_REFUSE}; END IF;
 IF op.state = 'PENDING' AND p_action <> 'CREATE_INVITED' THEN {_REFUSE}; END IF;
 IF op.state = 'PREPARED' AND (p_action = 'CREATE_INVITED' OR op.idp_subject IS DISTINCT FROM p_subject) THEN {_REFUSE}; END IF;
 IF op.state NOT IN ('PENDING','PREPARED') THEN {_REFUSE}; END IF;
 authority_ok := bam_auth.provisioning_source_ok_v1(op.id, t);

 IF p_action = 'DEACTIVATE_REFUSED' THEN
  IF authority_ok THEN {_REFUSE}; END IF;  -- the caller cannot assert a refusal the server does not see
 ELSIF NOT authority_ok THEN
  {_REFUSE};
 END IF;

 SELECT * INTO usr FROM sbam.users u WHERE u.tenant_id = t AND (u.id = sub OR u.keycloak_sub = p_subject OR lower(u.email) = mail) FOR UPDATE;
 IF FOUND AND (usr.id <> sub OR usr.keycloak_sub <> p_subject OR lower(usr.email) <> mail OR usr.created_by IS DISTINCT FROM op.created_by
   OR usr.portal_roles <> ARRAY['sbam-fde']::varchar[] OR usr.deleted_at IS NOT NULL) THEN
  {_REFUSE};  -- an unrelated account is never adopted, activated or deactivated
 END IF;
 IF EXISTS (SELECT 1 FROM sbam.users u WHERE u.tenant_id = t AND u.id <> COALESCE(usr.id, sub)
            AND (u.keycloak_sub = p_subject OR lower(u.email) = mail)) THEN {_REFUSE}; END IF;

 IF p_action = 'CREATE_INVITED' THEN
  IF FOUND THEN
   IF usr.status NOT IN ('INVITED','ACTIVE') THEN {_REFUSE}; END IF;
   RETURN 'REPLAY';
  END IF;
  INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,created_by,created_at,updated_at,row_version)
   VALUES(sub,t,p_subject,mail,ARRAY['sbam-fde']::varchar[],'INVITED',op.created_by,nowts,nowts,1);
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at)
   VALUES(gen_random_uuid(),t,'system','PROVISIONING_MIRROR_CREATED','user',sub::text,
    jsonb_build_object('operation_id',op.id,'roles',jsonb_build_array('sbam-fde')),'provisioning:'||op.id::text,nowts);
  RETURN 'INVITED';
 END IF;

 IF NOT FOUND THEN {_REFUSE}; END IF;
 IF p_action = 'ACTIVATE' THEN
  IF usr.status = 'ACTIVE' THEN RETURN 'REPLAY'; END IF;
  IF usr.status <> 'INVITED' OR usr.idp_sync_pending_at IS NOT NULL THEN {_REFUSE}; END IF;
  UPDATE sbam.users SET status='ACTIVE', updated_at=nowts, row_version=row_version+1 WHERE id = usr.id;
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at)
   VALUES(gen_random_uuid(),t,'system','PROVISIONING_MIRROR_ACTIVATED','user',usr.id::text,
    jsonb_build_object('operation_id',op.id),'provisioning:'||op.id::text,nowts);
  RETURN 'ACTIVE';
 END IF;

 IF usr.status = 'DEACTIVATED' THEN RETURN 'REPLAY'; END IF;
 UPDATE sbam.users SET status='DEACTIVATED', updated_at=nowts, row_version=row_version+1,
   idp_synced_roles = CASE WHEN idp_sync_pending_at IS NULL THEN portal_roles ELSE idp_synced_roles END,
   idp_sync_pending_at = COALESCE(idp_sync_pending_at, nowts)
  WHERE id = usr.id;
 INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,before,after,correlation_id,at)
  VALUES(gen_random_uuid(),t,'system','USER_DEACTIVATED','user',usr.id::text,jsonb_build_object('status',usr.status),
   jsonb_build_object('status','DEACTIVATED','reason','PROVISIONING_REFUSED'),'provisioning:'||op.id::text,nowts);
 RETURN 'DEACTIVATED';
END $$;
"""

_ALL = (*MIRROR_SIGNATURES, *INTERNAL)
_OWNERSHIP = tuple(f"ALTER FUNCTION {s} OWNER TO {OWNER}" for s in _ALL) + tuple(
    f"REVOKE ALL ON FUNCTION {s} FROM PUBLIC" for s in _ALL
)

OWNER_GRANTS = (
    # Whole-row reads (the routine selects rowtypes); a row lock needs a column UPDATE privilege that is never used.
    f"GRANT SELECT, UPDATE (updated_at) ON sbam.identity_provisioning_operations TO {OWNER}",
    f"GRANT SELECT ON sbam.invitations TO {OWNER}",
    f"GRANT SELECT (id,status,keycloak_org_id) ON sbam.tenants TO {OWNER}",
    f"GRANT SELECT, INSERT (id,tenant_id,keycloak_sub,email,portal_roles,status,created_by,created_at,updated_at,row_version), "
    f"UPDATE (status,portal_roles,idp_sync_pending_at,idp_synced_roles,updated_at,row_version) ON sbam.users TO {OWNER}",
    # APPROVAL source (ADR 0050): the routine re-reads the consumed approval on every call; nothing else of it
    f"GRANT SELECT (id,tenant_id,state,actor_id,request_snapshot) ON sbam.account_approvals TO {OWNER}",
    f"GRANT INSERT ON sbam.audit_log TO {OWNER}",
)


def provisioning_ddl() -> tuple[str, ...]:
    """Maintenance recipe on top of an installed central authority (`caller_tenant_v1` exists). No caller grant here."""
    return (*OWNER_GRANTS, ROUTINES_SQL, *_OWNERSHIP)


def provisioning_grants(group: str) -> tuple[str, ...]:
    """EXECUTE for ONE runtime group (the JOB group). Never COMMAND, PRIVATE or READ."""
    return (
        f"GRANT USAGE ON SCHEMA bam_auth TO {group}",
        *(f"GRANT EXECUTE ON FUNCTION {s} TO {group}" for s in MIRROR_SIGNATURES),
    )
