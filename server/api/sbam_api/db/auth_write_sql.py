# ruff: noqa: E501
"""Central authority SQL write core: tenant-bound session authority (ADR 0025/0053 target).

FINAL CONTRACT (this module is the contract; `docs/security/central-authority-contract.md` explains it).

Schema `bam_auth`, functions owned by `bam_auth_owner` (NOLOGIN, no attributes, no BYPASSRLS, no
membership), SECURITY DEFINER, fixed `search_path=pg_catalog,pg_temp`, schema-qualified objects, PUBLIC
revoked, no dynamic SQL, bounded and typed arguments, one fixed diagnostic. EXECUTE goes only to the
tenant principals (the runtime groups `bam_rt_*`): every function derives the caller's TENANT from
`bam_guard.tenant_binding()` (the authenticated `session_user`), never from an argument, so a login can
act on its own tenant's sessions only. Raw DML on the authority tables is held by the owner alone.

Functions
- `admit_session_v1`   gate admission (security-only transaction, caller commits an ALLOW *and* a DENY
                       so the terminal state persists): first-sight registration of principal/identity/
                       family/binding/admission/lease from a verified token, then evaluation against
                       CURRENT central state: issuer ACTIVE, user ACTIVE and bound to this subject,
                       principal ACTIVE and captured epoch current, family ACTIVE and captured generation
                       current, binding ACTIVE at the captured revision, lease not idle/absolute expired.
- `hold_central_v1`    JOINED authority, phase R0/R1 (issuer, principal, family): `FOR SHARE`, held to the
                       business COMMIT. Raises SQLSTATE SBAUT on any stale authority.
- `hold_lease_v1`      JOINED authority, phase R5 (binding, admission, lease): `FOR SHARE`, after the
                       tenant/project/user locks. A revocation is an UPDATE of those rows, so it waits
                       for in-flight writers and is linearised strictly before or after them.
- `revoke_session_v1`  logout: revokes the IdP-session family (global); ownership proven by an admission
                       of THIS tenant for that sid.
- `retire_binding_v1`  a deactivation/role change in THIS tenant bumps the user's binding revision, so
                       every admission captured under the old revision is dead even if the user is
                       later reactivated (a reactivated account signs in again, new session).
- `revoke_all_v1`      logout everywhere: bumps the principal's security epoch (every admission of every
                       tenant captured under the old epoch is dead), ownership proven the same way.

Lock order (approved TARGET-LOCK-PROTOCOL): R0 issuer -> R1 principal -> family -> R2 tenant -> R3
project -> R4 user -> R5 binding -> admission -> lease. `admit_session_v1` follows the same order.

Revocation/epoch/audit rules are enforced by the central transition triggers
(`db/central_security.py`); this module only performs transitions those triggers allow.
"""

from __future__ import annotations

OWNER = "bam_auth_owner"
SQLSTATE = "SBAUT"
SIGNATURES = (
    "bam_auth.admit_session_v1(text,text,text,text,uuid,timestamptz,integer,integer,boolean)",
    "bam_auth.hold_central_v1(text,text,text)",
    "bam_auth.hold_lease_v1(text,text,text,uuid)",
    "bam_auth.revoke_session_v1(text,text)",
    "bam_auth.revoke_all_v1(text,text,text)",
    "bam_auth.retire_binding_v1(text,text)",
)
_INTERNAL = ("bam_auth.caller_tenant_v1()",)
AUTHORITY_TABLES = (
    "identity_issuers",
    "global_principals",
    "principal_identities",
    "tenant_principal_bindings",
    "global_session_families",
    "global_security_operations",
    "customer_session_admissions",
    "customer_session_leases",
    "customer_security_epochs",
    "customer_session_operations",
)
FAMILY_RETAIN_DAYS = 30
TOUCH_SECONDS = 30  # a human request refreshes last_interactive_at at most this often

ROUTINES_SQL = r"""
CREATE FUNCTION bam_auth.caller_tenant_v1() RETURNS uuid
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid;
BEGIN
 SELECT b.tenant_id INTO t FROM bam_guard.tenant_binding() b;
 IF t IS NULL THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 RETURN t;
END $$;

CREATE FUNCTION bam_auth.admit_session_v1(
 p_issuer text, p_subject text, p_sid text, p_client text, p_user_id uuid,
 p_auth_time timestamptz, p_idle_seconds integer, p_absolute_seconds integer, p_human boolean)
RETURNS TABLE(outcome text, reason text, expires_at timestamptz, idle_expires_at timestamptz)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
 t uuid; nowts timestamptz; iss sbam.identity_issuers%ROWTYPE; usr record;
 pid uuid; princ sbam.global_principals%ROWTYPE; fam sbam.global_session_families%ROWTYPE;
 bnd sbam.tenant_principal_bindings%ROWTYPE; adm sbam.customer_session_admissions%ROWTYPE;
 lse sbam.customer_session_leases%ROWTYPE; aud uuid; idle integer; absl integer;
 idle_at timestamptz; abs_at timestamptz; why text;
BEGIN
 IF p_issuer IS NULL OR length(p_issuer) NOT BETWEEN 1 AND 2048
  OR p_subject IS NULL OR length(p_subject) NOT BETWEEN 1 AND 255
  OR p_sid IS NULL OR length(p_sid) NOT BETWEEN 1 AND 255
  OR p_client IS NULL OR length(p_client) NOT BETWEEN 1 AND 255
  OR octet_length(p_issuer)+octet_length(p_subject)+octet_length(p_sid) > 2000
  OR p_user_id IS NULL OR p_auth_time IS NULL OR p_human IS NULL
  OR p_idle_seconds IS NULL OR p_idle_seconds NOT BETWEEN 1 AND 43200
  OR p_absolute_seconds IS NULL OR p_absolute_seconds NOT BETWEEN p_idle_seconds AND 43200 THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 t := bam_auth.caller_tenant_v1();
 nowts := clock_timestamp();
 IF p_auth_time > nowts + interval '30 seconds' THEN
  RETURN QUERY SELECT 'DENY'::text,'no_current_grant'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 -- R0 issuer (registered by the operator; never created from a request)
 SELECT i.* INTO iss FROM sbam.identity_issuers i
  WHERE i.issuer_uri=p_issuer AND i.lifecycle='ACTIVE' FOR SHARE;
 IF NOT FOUND THEN
  RETURN QUERY SELECT 'DENY'::text,'no_current_grant'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 -- the tenant's own membership row (barrier-confined to this tenant) decides eligibility
 SELECT u.id, u.status, u.keycloak_sub, u.deleted_at INTO usr
  FROM sbam.users u WHERE u.tenant_id=t AND u.id=p_user_id FOR SHARE;
 IF NOT FOUND OR usr.deleted_at IS NOT NULL OR usr.status <> 'ACTIVE'
  OR usr.keycloak_sub IS DISTINCT FROM p_subject THEN
  RETURN QUERY SELECT 'DENY'::text,'no_current_grant'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 -- R1 principal: first sight of this verified issuer/subject registers it (never merged by email)
 PERFORM pg_advisory_xact_lock(hashtextextended('bam_auth:id:'||iss.issuer_id::text||':'||p_subject,0));
 SELECT x.principal_id INTO pid FROM sbam.principal_identities x
  WHERE x.issuer_id=iss.issuer_id AND x.subject=p_subject AND x.binding_state='ACTIVE';
 IF NOT FOUND THEN
  IF EXISTS(SELECT 1 FROM sbam.principal_identities x
            WHERE x.issuer_id=iss.issuer_id AND x.subject=p_subject) THEN
   RETURN QUERY SELECT 'DENY'::text,'no_current_grant'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
  END IF;
  aud := gen_random_uuid(); pid := gen_random_uuid();
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,correlation_id,at)
   VALUES(aud,t,p_subject,'PRINCIPAL_REGISTERED','principal',pid::text,'central-authority',nowts);
  INSERT INTO sbam.global_principals(principal_id,account_state,principal_security_epoch,audit_id,
   created_at,updated_at,row_version) VALUES(pid,'ACTIVE',1,aud,nowts,nowts,1);
  INSERT INTO sbam.principal_identities(issuer_id,subject,principal_id,binding_state,verified_at,
   evidence_ref,audit_id,created_at,updated_at,row_version)
   VALUES(iss.issuer_id,p_subject,pid,'ACTIVE',nowts,'verified-token-first-sight',aud,nowts,nowts,1);
 END IF;
 SELECT g.* INTO princ FROM sbam.global_principals g WHERE g.principal_id=pid FOR SHARE;
 IF NOT FOUND OR princ.account_state <> 'ACTIVE' THEN
  RETURN QUERY SELECT 'DENY'::text,'no_current_grant'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 -- family (issuer-qualified IdP session)
 SELECT f.* INTO fam FROM sbam.global_session_families f
  WHERE f.issuer_id=iss.issuer_id AND f.keycloak_sid=p_sid FOR SHARE;
 IF NOT FOUND THEN
  -- Authentication-invalidation horizon: a NEW session family (new sid) whose trusted,
  -- issuer-verified auth_time predates the principal's horizon is a stale authentication
  -- (logout-everywhere / credential or MFA reset / disable advanced it). Reject it even though
  -- the sid is new; epochs cover revocation of EXISTING families, the horizon covers new ones.
  -- Same-second tie goes to the invalidation event (logout wins): strict < on timestamptz, and
  -- auth_time is second-precision while the horizon is sub-second (clock_timestamp()).
  IF p_auth_time < princ.auth_valid_after THEN
   RETURN QUERY SELECT 'DENY'::text,'stale_authentication'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
  END IF;
  aud := gen_random_uuid();
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,correlation_id,at)
   VALUES(aud,t,p_subject,'SESSION_FAMILY_REGISTERED','session_family',p_sid,'central-authority',nowts);
  INSERT INTO sbam.global_session_families(family_id,issuer_id,subject,principal_id,keycloak_sid,
   family_generation,state,first_observed_at,retain_until,audit_id,created_at,updated_at,row_version)
   VALUES(gen_random_uuid(),iss.issuer_id,p_subject,pid,p_sid,1,'ACTIVE',nowts,
          nowts+make_interval(days=>30),aud,nowts,nowts,1)
   ON CONFLICT (issuer_id,keycloak_sid) DO NOTHING;
  SELECT f.* INTO fam FROM sbam.global_session_families f
   WHERE f.issuer_id=iss.issuer_id AND f.keycloak_sid=p_sid FOR SHARE;
 END IF;
 IF fam.principal_id <> pid OR fam.subject <> p_subject OR fam.state <> 'ACTIVE' THEN
  RETURN QUERY SELECT 'DENY'::text,'admission_revoked'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 -- tenant binding at its current revision
 SELECT b.* INTO bnd FROM sbam.tenant_principal_bindings b
  WHERE b.tenant_id=t AND b.user_id=p_user_id FOR SHARE;
 IF NOT FOUND THEN
  aud := gen_random_uuid();
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,correlation_id,at)
   VALUES(aud,t,p_subject,'TENANT_BINDING_REGISTERED','user',p_user_id::text,'central-authority',nowts);
  INSERT INTO sbam.tenant_principal_bindings(tenant_id,user_id,principal_id,binding_state,
   binding_revision,evidence_ref,audit_id,created_at,updated_at,row_version)
   VALUES(t,p_user_id,pid,'ACTIVE',1,'bam-membership-row',aud,nowts,nowts,1);
  SELECT b.* INTO bnd FROM sbam.tenant_principal_bindings b
   WHERE b.tenant_id=t AND b.user_id=p_user_id FOR SHARE;
 END IF;
 IF bnd.principal_id <> pid OR bnd.binding_state <> 'ACTIVE' THEN
  RETURN QUERY SELECT 'DENY'::text,'binding_changed'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 -- per-actor customer grant epoch, first sight (the joined command's CustomerAuthorityGuard compares
 -- it with the lease's grant_epoch). A later bump is a separate reviewed grant-change operation.
 INSERT INTO sbam.customer_security_epochs(id,tenant_id,actor_id,security_epoch,created_by,
  created_at,updated_at,row_version)
  VALUES(gen_random_uuid(),t,p_user_id,1,p_subject,nowts,nowts,1)
  ON CONFLICT (tenant_id,actor_id) DO NOTHING;
 -- admission: captures the epochs it was granted under
 SELECT a.* INTO adm FROM sbam.customer_session_admissions a
  WHERE a.tenant_id=t AND a.issuer=p_issuer AND a.subject=p_subject AND a.keycloak_sid=p_sid
  FOR UPDATE;
 IF NOT FOUND THEN
  INSERT INTO sbam.customer_session_admissions(id,tenant_id,actor_id,principal_id,issuer_id,family_id,
   principal_security_epoch,family_generation,tenant_binding_revision,issuer,subject,keycloak_sid,
   auth_generation,latest_full_auth_at,revoked,deny_until,created_by,created_at,updated_at,row_version)
   VALUES(gen_random_uuid(),t,p_user_id,pid,iss.issuer_id,fam.family_id,princ.principal_security_epoch,
    fam.family_generation,bnd.binding_revision,p_issuer,p_subject,p_sid,1,p_auth_time,false,p_auth_time,
    p_subject,nowts,nowts,1);
  SELECT a.* INTO adm FROM sbam.customer_session_admissions a
   WHERE a.tenant_id=t AND a.issuer=p_issuer AND a.subject=p_subject AND a.keycloak_sid=p_sid
   FOR UPDATE;
 END IF;
 why := NULL;
 IF adm.revoked THEN why := 'admission_revoked';
 ELSIF adm.principal_security_epoch <> princ.principal_security_epoch THEN why := 'admission_revoked';
 ELSIF adm.family_generation <> fam.family_generation THEN why := 'generation_superseded';
 ELSIF adm.tenant_binding_revision <> bnd.binding_revision THEN why := 'binding_changed';
 END IF;
 IF why IS NOT NULL THEN
  IF NOT adm.revoked THEN
   UPDATE sbam.customer_session_admissions SET revoked=true,terminal_reason=why,updated_at=nowts,
    row_version=row_version+1 WHERE id=adm.id;
  END IF;
  RETURN QUERY SELECT 'DENY'::text,why,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 -- lease (the tenant context; project context is serialised by the R3 project lock)
 SELECT l.* INTO lse FROM sbam.customer_session_leases l
  WHERE l.tenant_id=t AND l.admission_id=adm.id AND l.context_key='tenant' FOR UPDATE;
 IF NOT FOUND THEN
  INSERT INTO sbam.customer_session_leases(id,tenant_id,actor_id,admission_id,project_id,context_key,
   client_id,auth_generation,grant_epoch,recovery_generation,deployment_id,initial_auth_at,
   last_interactive_at,observed_at,idle_seconds,absolute_seconds,token_seconds,step_up_seconds,revoked,
   created_by,created_at,updated_at,row_version)
   VALUES(gen_random_uuid(),t,p_user_id,adm.id,NULL,'tenant',p_client,adm.auth_generation,1,1,'local',
    p_auth_time,nowts,nowts,p_idle_seconds,p_absolute_seconds,300,300,false,p_subject,nowts,nowts,1);
  SELECT l.* INTO lse FROM sbam.customer_session_leases l
   WHERE l.tenant_id=t AND l.admission_id=adm.id AND l.context_key='tenant' FOR UPDATE;
 END IF;
 IF lse.revoked THEN
  RETURN QUERY SELECT 'DENY'::text,'admission_revoked'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 -- limits only ever tighten for the life of a lease
 idle := least(lse.idle_seconds,p_idle_seconds); absl := least(lse.absolute_seconds,p_absolute_seconds);
 abs_at := lse.initial_auth_at + make_interval(secs=>absl);
 idle_at := lse.last_interactive_at + make_interval(secs=>idle);
 why := NULL;
 IF nowts >= abs_at THEN why := 'absolute_expired';
 ELSIF nowts >= idle_at THEN why := 'idle_expired'; END IF;
 IF why IS NOT NULL THEN
  UPDATE sbam.customer_session_leases SET revoked=true,terminal_reason=why,updated_at=nowts,
   row_version=row_version+1 WHERE id=lse.id;
  RETURN QUERY SELECT 'DENY'::text,why,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 IF (p_human AND nowts - lse.last_interactive_at >= make_interval(secs=>30))
  OR idle < lse.idle_seconds OR absl < lse.absolute_seconds THEN
  UPDATE sbam.customer_session_leases SET
   last_interactive_at=CASE WHEN p_human THEN nowts ELSE last_interactive_at END,
   observed_at=greatest(observed_at,nowts),idle_seconds=idle,absolute_seconds=absl,
   updated_at=nowts,row_version=row_version+1 WHERE id=lse.id;
  IF p_human THEN idle_at := nowts + make_interval(secs=>idle); END IF;
 END IF;
 RETURN QUERY SELECT 'ALLOW'::text,NULL::text,least(abs_at,idle_at),idle_at;
END $$;

CREATE FUNCTION bam_auth.hold_central_v1(p_issuer text, p_subject text, p_sid text)
RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; iss_id uuid; pid uuid; s record; adm record;
BEGIN
 IF p_issuer IS NULL OR p_subject IS NULL OR p_sid IS NULL
  OR length(p_issuer)>2048 OR length(p_subject)>255 OR length(p_sid)>255 THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 t := bam_auth.caller_tenant_v1();
 SELECT i.issuer_id INTO iss_id FROM sbam.identity_issuers i
  WHERE i.issuer_uri=p_issuer AND i.lifecycle='ACTIVE' FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;
 SELECT a.principal_id,a.principal_security_epoch AS epoch,a.family_generation AS gen,a.revoked
  INTO adm FROM sbam.customer_session_admissions a
  WHERE a.tenant_id=t AND a.issuer=p_issuer AND a.subject=p_subject AND a.keycloak_sid=p_sid;
 IF NOT FOUND OR adm.revoked THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;
 SELECT g.account_state,g.principal_security_epoch INTO s FROM sbam.global_principals g
  WHERE g.principal_id=adm.principal_id FOR SHARE;
 IF NOT FOUND OR s.account_state <> 'ACTIVE' OR s.principal_security_epoch <> adm.epoch THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 SELECT f.state,f.family_generation INTO s FROM sbam.global_session_families f
  WHERE f.issuer_id=iss_id AND f.keycloak_sid=p_sid FOR SHARE;
 IF NOT FOUND OR s.state <> 'ACTIVE' OR s.family_generation <> adm.gen THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
END $$;

CREATE FUNCTION bam_auth.hold_lease_v1(p_issuer text, p_subject text, p_sid text, p_user_id uuid)
RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; nowts timestamptz; adm sbam.customer_session_admissions%ROWTYPE; b record; l record;
 u record;
BEGIN
 IF p_issuer IS NULL OR p_subject IS NULL OR p_sid IS NULL OR p_user_id IS NULL
  OR length(p_issuer)>2048 OR length(p_subject)>255 OR length(p_sid)>255 THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 t := bam_auth.caller_tenant_v1();
 -- R4: the user must still be an ACTIVE member bound to this subject (the guard holds the row)
 SELECT g.status,g.keycloak_sub,g.deleted_at INTO u FROM sbam.users g
  WHERE g.tenant_id=t AND g.id=p_user_id FOR SHARE;
 IF NOT FOUND OR u.deleted_at IS NOT NULL OR u.status <> 'ACTIVE'
  OR u.keycloak_sub IS DISTINCT FROM p_subject THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 SELECT x.* INTO adm FROM sbam.customer_session_admissions x
  WHERE x.tenant_id=t AND x.issuer=p_issuer AND x.subject=p_subject AND x.keycloak_sid=p_sid
    AND x.actor_id=p_user_id FOR SHARE;
 IF NOT FOUND OR adm.revoked THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;
 SELECT g.binding_state,g.binding_revision INTO b FROM sbam.tenant_principal_bindings g
  WHERE g.tenant_id=t AND g.user_id=p_user_id FOR SHARE;
 IF NOT FOUND OR b.binding_state <> 'ACTIVE' OR b.binding_revision <> adm.tenant_binding_revision THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 SELECT x.revoked,x.initial_auth_at,x.last_interactive_at,x.idle_seconds,x.absolute_seconds INTO l
  FROM sbam.customer_session_leases x
  WHERE x.tenant_id=t AND x.admission_id=adm.id AND x.context_key='tenant' FOR SHARE;
 nowts := clock_timestamp();  -- sampled AFTER every wait above
 IF NOT FOUND OR l.revoked
  OR nowts >= l.initial_auth_at + make_interval(secs=>l.absolute_seconds)
  OR nowts >= l.last_interactive_at + make_interval(secs=>l.idle_seconds) THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
END $$;

CREATE FUNCTION bam_auth.revoke_session_v1(p_issuer text, p_sid text)
RETURNS boolean LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; nowts timestamptz; adm record; fam sbam.global_session_families%ROWTYPE; aud uuid;
BEGIN
 IF p_issuer IS NULL OR p_sid IS NULL OR length(p_issuer)>2048 OR length(p_sid)>255 THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 t := bam_auth.caller_tenant_v1(); nowts := clock_timestamp();
 SELECT a.family_id,a.principal_id,a.subject INTO adm FROM sbam.customer_session_admissions a
  WHERE a.tenant_id=t AND a.issuer=p_issuer AND a.keycloak_sid=p_sid;
 IF NOT FOUND THEN RETURN false; END IF;  -- not this tenant's session: nothing to prove or revoke
 SELECT f.* INTO fam FROM sbam.global_session_families f WHERE f.family_id=adm.family_id FOR UPDATE;
 IF fam.state = 'REVOKED' THEN RETURN true; END IF;
 aud := gen_random_uuid();
 INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,correlation_id,at)
  VALUES(aud,t,adm.subject,'SESSION_FAMILY_REVOKED','session_family',fam.family_id::text,
         'central-authority',nowts);
 UPDATE sbam.global_session_families SET state='REVOKED',revoked_at=nowts,
  family_generation=family_generation+1,retain_until=greatest(retain_until,nowts),audit_id=aud,
  updated_at=nowts,row_version=row_version+1 WHERE family_id=fam.family_id;
 INSERT INTO sbam.global_security_operations(operation_id,principal_id,family_id,operation_kind,
  request_key,intent_fingerprint,state,result_fingerprint,retain_until,audit_id,created_at,updated_at,
  row_version)
  VALUES(gen_random_uuid(),adm.principal_id,fam.family_id,'REVOKE_FAMILY','logout:'||fam.family_id::text,
   encode(sha256(convert_to('REVOKE_FAMILY:'||fam.family_id::text,'UTF8')),'hex'),'COMMITTED',
   encode(sha256(convert_to('revoked:'||fam.family_id::text,'UTF8')),'hex'),
   nowts+make_interval(days=>30),aud,nowts,nowts,1);
 UPDATE sbam.customer_session_admissions SET revoked=true,terminal_reason='revoked',updated_at=nowts,
  row_version=row_version+1 WHERE tenant_id=t AND family_id=fam.family_id AND NOT revoked;
 RETURN true;
END $$;

CREATE FUNCTION bam_auth.revoke_all_v1(p_issuer text, p_subject text, p_sid text)
RETURNS bigint LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; nowts timestamptz; adm record; aud uuid; epoch bigint;
BEGIN
 IF p_issuer IS NULL OR p_subject IS NULL OR p_sid IS NULL
  OR length(p_issuer)>2048 OR length(p_subject)>255 OR length(p_sid)>255 THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 t := bam_auth.caller_tenant_v1(); nowts := clock_timestamp();
 SELECT a.principal_id,a.family_id INTO adm FROM sbam.customer_session_admissions a
  WHERE a.tenant_id=t AND a.issuer=p_issuer AND a.subject=p_subject AND a.keycloak_sid=p_sid;
 IF NOT FOUND THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;
 PERFORM 1 FROM sbam.global_principals g WHERE g.principal_id=adm.principal_id FOR UPDATE;
 aud := gen_random_uuid();
 INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,correlation_id,at)
  VALUES(aud,t,p_subject,'PRINCIPAL_SESSIONS_REVOKED','principal',adm.principal_id::text,
         'central-authority',nowts);
 -- logout-everywhere: bump the epoch (kills every EXISTING admission) AND advance the
 -- authentication horizon (blocks a NEW sid carrying a pre-logout auth_time). Horizon is
 -- monotonic (greatest), defended further by the guard_auth_horizon trigger.
 UPDATE sbam.global_principals SET principal_security_epoch=principal_security_epoch+1,audit_id=aud,
  auth_valid_after=greatest(auth_valid_after,nowts),
  updated_at=nowts,row_version=row_version+1 WHERE principal_id=adm.principal_id
  RETURNING principal_security_epoch INTO epoch;
 INSERT INTO sbam.global_security_operations(operation_id,principal_id,operation_kind,request_key,
  intent_fingerprint,state,result_fingerprint,retain_until,audit_id,created_at,updated_at,row_version)
  VALUES(gen_random_uuid(),adm.principal_id,'REVOKE_ALL','all:'||epoch::text,
   encode(sha256(convert_to('REVOKE_ALL:'||adm.principal_id::text||':'||epoch::text,'UTF8')),'hex'),
   'COMMITTED',encode(sha256(convert_to('epoch:'||epoch::text,'UTF8')),'hex'),
   nowts+make_interval(days=>30),aud,nowts,nowts,1);
 RETURN epoch;
END $$;
"""

ROUTINES_SQL += r"""
CREATE FUNCTION bam_auth.retire_binding_v1(p_subject text, p_reason text)
RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; nowts timestamptz; b sbam.tenant_principal_bindings%ROWTYPE; aud uuid;
BEGIN
 IF p_subject IS NULL OR length(p_subject) NOT BETWEEN 1 AND 255
  OR p_reason IS NULL OR length(p_reason) NOT BETWEEN 1 AND 64 THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 t := bam_auth.caller_tenant_v1(); nowts := clock_timestamp();
 SELECT g.* INTO b FROM sbam.tenant_principal_bindings g
  JOIN sbam.users u ON u.tenant_id=g.tenant_id AND u.id=g.user_id
  WHERE g.tenant_id=t AND u.keycloak_sub=p_subject FOR UPDATE OF g;
 IF NOT FOUND THEN RETURN 0; END IF;  -- never signed in: no session to retire
 aud := gen_random_uuid();
 INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,correlation_id,after,at)
  VALUES(aud,t,'system','TENANT_BINDING_RETIRED','user',b.user_id::text,'central-authority',
         jsonb_build_object('reason',p_reason),nowts);
 UPDATE sbam.tenant_principal_bindings SET binding_revision=binding_revision+1,audit_id=aud,
  updated_at=nowts,row_version=row_version+1 WHERE tenant_id=t AND user_id=b.user_id;
 RETURN 1;
END $$;
"""

_ALL = (*SIGNATURES, *_INTERNAL)
_OWNERSHIP = tuple(f"ALTER FUNCTION {s} OWNER TO {OWNER}" for s in _ALL) + tuple(
    f"REVOKE ALL ON FUNCTION {s} FROM PUBLIC" for s in _ALL
)


def authority_ddl() -> tuple[str, ...]:
    """Maintenance recipe (run by the schema owner after `install_registry`/`install_barriers`).
    Creates nothing a request can reach: the owner holds all authority-table DML, callers only EXECUTE.
    """
    tables = ", ".join(f"sbam.{t}" for t in AUTHORITY_TABLES)
    return (
        "CREATE SCHEMA bam_auth AUTHORIZATION " + OWNER,
        "REVOKE ALL ON SCHEMA bam_auth FROM PUBLIC",
        f"ALTER DEFAULT PRIVILEGES FOR ROLE {OWNER} REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC",
        f"GRANT USAGE ON SCHEMA sbam, bam_guard TO {OWNER}",
        f"GRANT EXECUTE ON FUNCTION bam_guard.tenant_binding() TO {OWNER}",
        f"GRANT SELECT, INSERT, UPDATE ON {tables} TO {OWNER}",
        f"GRANT INSERT ON sbam.audit_log TO {OWNER}",
        f"GRANT SELECT (id,tenant_id,keycloak_sub,status,deleted_at) ON sbam.users TO {OWNER}",
        # FOR SHARE needs a column UPDATE privilege; one audit column, the row stays unchangeable.
        f"GRANT UPDATE (updated_at) ON sbam.users TO {OWNER}",
        ROUTINES_SQL,
        *_OWNERSHIP,
    )


def execute_grants(group: str) -> tuple[str, ...]:
    """EXECUTE for one runtime group/login (e.g. `bam_rt_command`): the public entry points only."""
    return (
        f"GRANT USAGE ON SCHEMA bam_auth TO {group}",
        *(f"GRANT EXECUTE ON FUNCTION {s} TO {group}" for s in SIGNATURES),
    )
