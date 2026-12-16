# ruff: noqa: E501
"""Platform ACCOUNT authority: reviewed `bam_platform` routines for a verified account that has NOT selected a
workspace (no tenant): `GET /me` and `GET /workspaces` before the picker. Owner `bam_platform_owner`.

Same rules as `platform_authority_sql.py` (the operator path it mirrors): SECURITY DEFINER, fixed search_path,
PUBLIC revoked, no dynamic SQL, bounded typed arguments, EXECUTE for ONE dedicated LOGIN (the workspace-resolution
LOGIN, never a tenant principal and never the legacy runtime role). FAIL-CLOSED: an unknown issuer / identity /
principal, a disabled principal, a revoked or superseded family, a stale epoch, an authentication older than the
invalidation horizon and an expired idle/absolute limit are all a DENY (the API answers 401).

- `account_admit_v1`        admits an account session. A PROVISIONED account (a BAM user row, ACTIVE or INVITED, in
                            any tenant) with no principal yet is registered on first sight, so a legitimate first
                            sign-in or zero-workspace user is admitted; an ORPHAN (no BAM user row), a retired identity
                            binding or a non-ACTIVE principal is denied. Checks: issuer ACTIVE, identity ACTIVE, principal ACTIVE, family
                            ACTIVE, captured principal epoch and family generation current, idle/absolute limits.
                            Commits ALLOW and DENY. No operator grant is involved.
- `account_revoke_session_v1` logout of an account session (the family is revoked, its generation bumped).
- `account_revoke_all_v1`   logout everywhere for a caller that has no tenant: bumps the principal's security epoch
                            AND the authentication horizon (kills every session of every tenant and blocks a new
                            sid carrying a pre-logout auth_time), exactly like `bam_auth.revoke_all_v1`.
"""

from sbam_api.db.platform_sql import OWNER

ACCOUNT_SIGNATURES = (
    "bam_platform.account_admit_v1(text,text,text,timestamptz,integer,integer,boolean)",
    "bam_platform.account_revoke_session_v1(text,text)",
    "bam_platform.account_revoke_all_v1(text,text,text)",
)

ROUTINES_SQL = r"""
CREATE FUNCTION bam_platform.account_admit_v1(p_issuer text, p_subject text, p_sid text,
 p_auth_time timestamptz, p_idle_seconds integer, p_absolute_seconds integer, p_human boolean)
RETURNS TABLE(outcome text, reason text, expires_at timestamptz, idle_expires_at timestamptz)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE nowts timestamptz := clock_timestamp(); iss uuid; pid uuid; pr sbam.global_principals%ROWTYPE;
 fam sbam.global_session_families%ROWTYPE; os sbam.account_sessions%ROWTYPE; aud uuid; idle_at timestamptz; abs_at timestamptz; why text;
BEGIN
 IF p_issuer IS NULL OR length(p_issuer) NOT BETWEEN 1 AND 2048 OR p_subject IS NULL OR length(p_subject) NOT BETWEEN 1 AND 255
  OR p_sid IS NULL OR length(p_sid) NOT BETWEEN 1 AND 255 OR p_auth_time IS NULL OR p_human IS NULL
  OR p_idle_seconds IS NULL OR p_idle_seconds NOT BETWEEN 1 AND 43200
  OR p_absolute_seconds IS NULL OR p_absolute_seconds NOT BETWEEN p_idle_seconds AND 43200 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 IF p_auth_time > nowts + interval '30 seconds' THEN
  RETURN QUERY SELECT 'DENY'::text,'no_current_grant'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 SELECT issuer_id INTO iss FROM sbam.identity_issuers WHERE issuer_uri=p_issuer AND lifecycle='ACTIVE' FOR SHARE;
 SELECT x.principal_id INTO pid FROM sbam.principal_identities x WHERE x.issuer_id=iss AND x.subject=p_subject AND x.binding_state='ACTIVE';
 IF iss IS NOT NULL AND pid IS NULL THEN
  -- First sight of a PROVISIONED account (a BAM user row exists for this subject in some tenant, not deleted,
  -- ACTIVE or INVITED): register its principal exactly as the tenant admission does, so a legitimate user who has
  -- not selected a workspace yet (first sign-in, or zero workspaces) is admitted. A subject with NO BAM user row
  -- is an ORPHAN (an unprovisioned IdP user) and a retired/blocked identity binding stays retired: both DENY below.
  PERFORM pg_advisory_xact_lock(hashtextextended('bam_auth:id:'||iss::text||':'||p_subject,0));
  SELECT x.principal_id INTO pid FROM sbam.principal_identities x WHERE x.issuer_id=iss AND x.subject=p_subject AND x.binding_state='ACTIVE';
  IF pid IS NULL AND NOT EXISTS(SELECT 1 FROM sbam.principal_identities x WHERE x.issuer_id=iss AND x.subject=p_subject)
   AND EXISTS(SELECT 1 FROM sbam.users u WHERE u.keycloak_sub=p_subject AND u.deleted_at IS NULL AND u.status IN ('ACTIVE','INVITED')) THEN
   aud := gen_random_uuid(); pid := gen_random_uuid();
   INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id,at)
    VALUES(aud,p_subject,'PRINCIPAL_REGISTERED','principal',pid::text,'account',nowts);
   INSERT INTO sbam.global_principals(principal_id,account_state,principal_security_epoch,audit_id,created_at,updated_at,row_version)
    VALUES(pid,'ACTIVE',1,aud,nowts,nowts,1);
   INSERT INTO sbam.principal_identities(issuer_id,subject,principal_id,binding_state,verified_at,evidence_ref,audit_id,created_at,updated_at,row_version)
    VALUES(iss,p_subject,pid,'ACTIVE',nowts,'verified-token-first-sight',aud,nowts,nowts,1);
  END IF;
 END IF;
 IF iss IS NULL OR pid IS NULL THEN
  RETURN QUERY SELECT 'DENY'::text,'no_current_grant'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 SELECT g.* INTO pr FROM sbam.global_principals g WHERE g.principal_id=pid FOR SHARE;
 IF pr.account_state <> 'ACTIVE' THEN
  RETURN QUERY SELECT 'DENY'::text,'no_current_grant'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 SELECT f.* INTO fam FROM sbam.global_session_families f WHERE f.issuer_id=iss AND f.keycloak_sid=p_sid FOR SHARE;
 IF NOT FOUND THEN
  -- authentication-invalidation horizon applies to accounts too: a new sid with a pre-horizon
  -- auth_time is a stale authentication (global logout / credential reset / disable advanced it).
  IF p_auth_time < pr.auth_valid_after THEN
   RETURN QUERY SELECT 'DENY'::text,'stale_authentication'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
  END IF;
  aud := gen_random_uuid();
  INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id,at)
   VALUES(aud,p_subject,'SESSION_FAMILY_REGISTERED','session_family',p_sid,'account',nowts);
  INSERT INTO sbam.global_session_families(family_id,issuer_id,subject,principal_id,keycloak_sid,family_generation,state,first_observed_at,retain_until,audit_id,created_at,updated_at,row_version)
   VALUES(gen_random_uuid(),iss,p_subject,pid,p_sid,1,'ACTIVE',nowts,nowts+make_interval(days=>30),aud,nowts,nowts,1)
   ON CONFLICT (issuer_id,keycloak_sid) DO NOTHING;
  SELECT f.* INTO fam FROM sbam.global_session_families f WHERE f.issuer_id=iss AND f.keycloak_sid=p_sid FOR SHARE;
 END IF;
 IF fam.principal_id <> pid OR fam.state <> 'ACTIVE' THEN
  RETURN QUERY SELECT 'DENY'::text,'admission_revoked'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 SELECT s.* INTO os FROM sbam.account_sessions s WHERE s.family_id=fam.family_id FOR UPDATE;
 IF NOT FOUND THEN
  INSERT INTO sbam.account_sessions(family_id,principal_epoch,family_generation,initial_auth_at,last_interactive_at,revoked,created_at,updated_at)
   VALUES(fam.family_id,pr.principal_security_epoch,fam.family_generation,p_auth_time,nowts,false,nowts,nowts);
  SELECT s.* INTO os FROM sbam.account_sessions s WHERE s.family_id=fam.family_id FOR UPDATE;
 END IF;
 why := NULL;
 IF os.revoked THEN why := 'admission_revoked';
 ELSIF os.principal_epoch <> pr.principal_security_epoch THEN why := 'admission_revoked';
 ELSIF os.family_generation <> fam.family_generation THEN why := 'generation_superseded';
 END IF;
 abs_at := os.initial_auth_at + make_interval(secs=>p_absolute_seconds);
 idle_at := os.last_interactive_at + make_interval(secs=>p_idle_seconds);
 IF why IS NULL AND nowts >= abs_at THEN why := 'absolute_expired';
 ELSIF why IS NULL AND nowts >= idle_at THEN why := 'idle_expired'; END IF;
 IF why IS NOT NULL THEN
  IF NOT os.revoked THEN
   UPDATE sbam.account_sessions SET revoked=true,terminal_reason=why,updated_at=nowts WHERE family_id=os.family_id;
  END IF;
  RETURN QUERY SELECT 'DENY'::text,why,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 IF p_human AND nowts - os.last_interactive_at >= make_interval(secs=>30) THEN
  UPDATE sbam.account_sessions SET last_interactive_at=nowts,updated_at=nowts WHERE family_id=os.family_id;
  idle_at := nowts + make_interval(secs=>p_idle_seconds);
 END IF;
 RETURN QUERY SELECT 'ALLOW'::text,NULL::text,least(abs_at,idle_at),idle_at;
END $$;

CREATE FUNCTION bam_platform.account_revoke_session_v1(p_issuer text, p_sid text)
RETURNS boolean LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE fam sbam.global_session_families%ROWTYPE; aud uuid; nowts timestamptz := clock_timestamp();
BEGIN
 IF p_issuer IS NULL OR p_sid IS NULL OR length(p_issuer)>2048 OR length(p_sid)>255 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 SELECT f.* INTO fam FROM sbam.global_session_families f JOIN sbam.identity_issuers i ON i.issuer_id=f.issuer_id
  WHERE i.issuer_uri=p_issuer AND f.keycloak_sid=p_sid FOR UPDATE OF f;
 IF NOT FOUND OR NOT EXISTS(SELECT 1 FROM sbam.account_sessions WHERE family_id=fam.family_id) THEN RETURN false; END IF;
 IF fam.state='REVOKED' THEN RETURN true; END IF;
 aud := gen_random_uuid();
 INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id,at)
  VALUES(aud,fam.subject,'SESSION_FAMILY_REVOKED','session_family',fam.family_id::text,'account',nowts);
 UPDATE sbam.global_session_families SET state='REVOKED',revoked_at=nowts,family_generation=family_generation+1,
  retain_until=greatest(retain_until,nowts),audit_id=aud,updated_at=nowts,row_version=row_version+1 WHERE family_id=fam.family_id;
 UPDATE sbam.account_sessions SET revoked=true,terminal_reason='revoked',updated_at=nowts WHERE family_id=fam.family_id AND NOT revoked;
 RETURN true;
END $$;

CREATE FUNCTION bam_platform.account_revoke_all_v1(p_issuer text, p_subject text, p_sid text)
RETURNS bigint LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE fam sbam.global_session_families%ROWTYPE; aud uuid; epoch bigint; nowts timestamptz := clock_timestamp();
BEGIN
 IF p_issuer IS NULL OR p_subject IS NULL OR p_sid IS NULL
  OR length(p_issuer)>2048 OR length(p_subject)>255 OR length(p_sid)>255 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 -- ownership proof: the caller's own admitted account session (issuer, sid) of THIS subject
 SELECT f.* INTO fam FROM sbam.global_session_families f JOIN sbam.identity_issuers i ON i.issuer_id=f.issuer_id
  WHERE i.issuer_uri=p_issuer AND f.keycloak_sid=p_sid AND f.subject=p_subject
    AND EXISTS(SELECT 1 FROM sbam.account_sessions s WHERE s.family_id=f.family_id);
 IF NOT FOUND THEN RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023'; END IF;
 PERFORM 1 FROM sbam.global_principals g WHERE g.principal_id=fam.principal_id FOR UPDATE;
 aud := gen_random_uuid();
 INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id,at)
  VALUES(aud,p_subject,'PRINCIPAL_SESSIONS_REVOKED','principal',fam.principal_id::text,'account',nowts);
 UPDATE sbam.global_principals SET principal_security_epoch=principal_security_epoch+1,audit_id=aud,
  auth_valid_after=greatest(auth_valid_after,nowts),updated_at=nowts,row_version=row_version+1
  WHERE principal_id=fam.principal_id RETURNING principal_security_epoch INTO epoch;
 INSERT INTO sbam.global_security_operations(operation_id,principal_id,operation_kind,request_key,intent_fingerprint,state,result_fingerprint,retain_until,audit_id,created_at,updated_at,row_version)
  VALUES(gen_random_uuid(),fam.principal_id,'REVOKE_ALL','all:'||epoch::text,
   encode(sha256(convert_to('REVOKE_ALL:'||fam.principal_id::text||':'||epoch::text,'UTF8')),'hex'),
   'COMMITTED',encode(sha256(convert_to('epoch:'||epoch::text,'UTF8')),'hex'),nowts+make_interval(days=>30),aud,nowts,nowts,1);
 RETURN epoch;
END $$;
"""

_OWNERSHIP = tuple(f"ALTER FUNCTION {s} OWNER TO {OWNER}" for s in ACCOUNT_SIGNATURES) + tuple(
    f"REVOKE ALL ON FUNCTION {s} FROM PUBLIC" for s in ACCOUNT_SIGNATURES
)


def account_ddl() -> tuple[str, ...]:
    """Run after `platform_ddl()` and `operator_ddl()` (the owner already has BYPASSRLS and the identity tables)."""
    return (
        f"GRANT SELECT, INSERT, UPDATE ON sbam.account_sessions TO {OWNER}",
        ROUTINES_SQL,
        *_OWNERSHIP,
    )


def account_grants(login: str) -> tuple[str, ...]:
    return (
        f"GRANT USAGE ON SCHEMA bam_platform TO {login}",
        *(f"GRANT EXECUTE ON FUNCTION {s} TO {login}" for s in ACCOUNT_SIGNATURES),
    )
