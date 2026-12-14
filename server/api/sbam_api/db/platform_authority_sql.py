# ruff: noqa: E501
"""Platform operator authority: reviewed `bam_platform` routines (ADR 0049), owner `bam_platform_owner`.

Same rules as `db/platform_sql.py`: SECURITY DEFINER, fixed search_path, PUBLIC revoked, no dynamic SQL,
bounded typed arguments, EXECUTE for ONE dedicated operator LOGIN (never a tenant principal).

- `operator_register_issuer_v1`  an identity issuer becomes ACTIVE (audited); never from a request.
- `operator_grant_v1`            registers a principal for an issuer/subject and grants it operator
                                 authority (audited, revocable). A realm role is never enough.
- `operator_revoke_grant_v1`     revokes a grant and bumps the principal epoch (all its sessions die).
                                 Two-person rule: the acting operator must be a DIFFERENT active one.
- `operator_admit_v1`            admits a platform-operator session (no tenant): issuer ACTIVE, identity
                                 ACTIVE, principal ACTIVE, grant ACTIVE, family ACTIVE, captured epoch
                                 and generation current, idle/absolute limits. Commits ALLOW and DENY.
- `operator_revoke_session_v1`   operator logout.
- `operator_disable_principal_v1` / `operator_reset_credentials_v1`
                                 CROSS-PRINCIPAL authority: disable an account, or authorise a password/
                                 MFA reset, by bumping the target's security epoch (every session of the
                                 target in every tenant dies) with an idempotent, audited operation row.
                                 The actor must be an ACTIVE operator; a target that is itself an operator
                                 may only be acted on by a different operator (break-glass needs two).
"""

from sbam_api.db.platform_sql import OWNER

OPERATOR_SIGNATURES = (
    "bam_platform.operator_register_issuer_v1(text,text,text)",
    "bam_platform.operator_grant_v1(text,text,text)",
    "bam_platform.operator_revoke_grant_v1(uuid,uuid,text)",
    "bam_platform.operator_admit_v1(text,text,text,timestamptz,integer,integer,boolean)",
    "bam_platform.operator_revoke_session_v1(text,text)",
    "bam_platform.operator_disable_principal_v1(uuid,uuid,text,text)",
    "bam_platform.operator_reset_credentials_v1(uuid,uuid,text,text,text)",
    "bam_platform.operator_principal_v1(text,text)",
)
ADMIT_ONLY = (
    "bam_platform.operator_admit_v1(text,text,text,timestamptz,integer,integer,boolean)",
    "bam_platform.operator_revoke_session_v1(text,text)",
)

ROUTINES_SQL = r"""
CREATE FUNCTION bam_platform.operator_register_issuer_v1(p_uri text, p_policy text, p_operator text)
RETURNS uuid LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE iid uuid; aud uuid; nowts timestamptz := clock_timestamp();
BEGIN
 IF p_uri IS NULL OR length(p_uri) NOT BETWEEN 1 AND 2000 OR p_policy IS NULL OR length(p_policy)<1
  OR p_operator IS NULL OR length(p_operator) NOT BETWEEN 1 AND 100 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 SELECT issuer_id INTO iid FROM sbam.identity_issuers WHERE issuer_uri=p_uri;
 IF FOUND THEN RETURN iid; END IF;
 aud := gen_random_uuid(); iid := gen_random_uuid();
 INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id,at)
  VALUES(aud,'operator:'||p_operator,'ISSUER_REGISTERED','identity_issuer',iid::text,'operator',nowts);
 INSERT INTO sbam.identity_issuers(issuer_id,issuer_uri,config_version,client_policy_ref,lifecycle,
  audit_id,created_at,updated_at,row_version) VALUES(iid,p_uri,1,p_policy,'ACTIVE',aud,nowts,nowts,1);
 RETURN iid;
END $$;

CREATE FUNCTION bam_platform.operator_principal_v1(p_issuer text, p_subject text)
RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT x.principal_id FROM sbam.principal_identities x JOIN sbam.identity_issuers i ON i.issuer_id=x.issuer_id
 WHERE i.issuer_uri=p_issuer AND x.subject=p_subject AND x.binding_state='ACTIVE'
$$;

CREATE FUNCTION bam_platform.operator_grant_v1(p_issuer text, p_subject text, p_operator text)
RETURNS uuid LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE iss uuid; pid uuid; aud uuid; nowts timestamptz := clock_timestamp();
BEGIN
 IF p_issuer IS NULL OR p_subject IS NULL OR length(p_subject) NOT BETWEEN 1 AND 255
  OR p_operator IS NULL OR length(p_operator) NOT BETWEEN 1 AND 100 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 SELECT issuer_id INTO iss FROM sbam.identity_issuers WHERE issuer_uri=p_issuer AND lifecycle='ACTIVE';
 IF NOT FOUND THEN RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('bam_auth:id:'||iss::text||':'||p_subject,0));
 SELECT principal_id INTO pid FROM sbam.principal_identities WHERE issuer_id=iss AND subject=p_subject;
 aud := gen_random_uuid();
 INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id,at)
  VALUES(aud,'operator:'||p_operator,'OPERATOR_GRANTED','principal',coalesce(pid::text,p_subject),'operator',nowts);
 IF pid IS NULL THEN
  pid := gen_random_uuid();
  INSERT INTO sbam.global_principals(principal_id,account_state,principal_security_epoch,audit_id,created_at,updated_at,row_version)
   VALUES(pid,'ACTIVE',1,aud,nowts,nowts,1);
  INSERT INTO sbam.principal_identities(issuer_id,subject,principal_id,binding_state,verified_at,evidence_ref,audit_id,created_at,updated_at,row_version)
   VALUES(iss,p_subject,pid,'ACTIVE',nowts,'operator-grant:'||p_operator,aud,nowts,nowts,1);
 END IF;
 INSERT INTO sbam.operator_grants(principal_id,state,granted_by,audit_id,created_at,row_version)
  VALUES(pid,'ACTIVE',p_operator,aud,nowts,1)
  ON CONFLICT (principal_id) DO UPDATE SET state='ACTIVE',revoked_at=NULL,granted_by=p_operator,audit_id=aud,row_version=sbam.operator_grants.row_version+1
  WHERE sbam.operator_grants.state='REVOKED';
 RETURN pid;
END $$;

CREATE FUNCTION bam_platform.operator_revoke_grant_v1(p_target uuid, p_actor uuid, p_reason text)
RETURNS bigint LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE aud uuid; epoch bigint; nowts timestamptz := clock_timestamp();
BEGIN
 IF p_target IS NULL OR p_actor IS NULL OR p_target = p_actor OR p_reason IS NULL OR length(p_reason) NOT BETWEEN 1 AND 200 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 IF NOT EXISTS(SELECT 1 FROM sbam.operator_grants WHERE principal_id=p_actor AND state='ACTIVE') THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 PERFORM 1 FROM sbam.global_principals WHERE principal_id=p_target FOR UPDATE;
 aud := gen_random_uuid();
 INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id,after,at)
  VALUES(aud,'operator:'||p_actor::text,'OPERATOR_REVOKED','principal',p_target::text,'operator',jsonb_build_object('reason',p_reason),nowts);
 UPDATE sbam.operator_grants SET state='REVOKED',revoked_at=nowts,audit_id=aud,row_version=row_version+1
  WHERE principal_id=p_target AND state='ACTIVE';
 IF NOT FOUND THEN RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023'; END IF;
 UPDATE sbam.global_principals SET principal_security_epoch=principal_security_epoch+1,audit_id=aud,updated_at=nowts,row_version=row_version+1
  WHERE principal_id=p_target RETURNING principal_security_epoch INTO epoch;
 RETURN epoch;
END $$;

CREATE FUNCTION bam_platform.operator_admit_v1(p_issuer text, p_subject text, p_sid text,
 p_auth_time timestamptz, p_idle_seconds integer, p_absolute_seconds integer, p_human boolean)
RETURNS TABLE(outcome text, reason text, expires_at timestamptz, idle_expires_at timestamptz)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE nowts timestamptz := clock_timestamp(); iss uuid; pid uuid; pr sbam.global_principals%ROWTYPE;
 fam sbam.global_session_families%ROWTYPE; os sbam.operator_sessions%ROWTYPE; aud uuid; idle_at timestamptz; abs_at timestamptz; why text;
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
 IF iss IS NULL OR pid IS NULL THEN
  RETURN QUERY SELECT 'DENY'::text,'no_current_grant'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 SELECT g.* INTO pr FROM sbam.global_principals g WHERE g.principal_id=pid FOR SHARE;
 IF pr.account_state <> 'ACTIVE' OR NOT EXISTS(SELECT 1 FROM sbam.operator_grants WHERE principal_id=pid AND state='ACTIVE') THEN
  RETURN QUERY SELECT 'DENY'::text,'no_current_grant'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 SELECT f.* INTO fam FROM sbam.global_session_families f WHERE f.issuer_id=iss AND f.keycloak_sid=p_sid FOR SHARE;
 IF NOT FOUND THEN
  -- authentication-invalidation horizon applies to operators too: a new sid with a pre-horizon
  -- auth_time is a stale authentication (global logout / credential reset / disable advanced it).
  IF p_auth_time < pr.auth_valid_after THEN
   RETURN QUERY SELECT 'DENY'::text,'stale_authentication'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
  END IF;
  aud := gen_random_uuid();
  INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id,at)
   VALUES(aud,p_subject,'SESSION_FAMILY_REGISTERED','session_family',p_sid,'operator',nowts);
  INSERT INTO sbam.global_session_families(family_id,issuer_id,subject,principal_id,keycloak_sid,family_generation,state,first_observed_at,retain_until,audit_id,created_at,updated_at,row_version)
   VALUES(gen_random_uuid(),iss,p_subject,pid,p_sid,1,'ACTIVE',nowts,nowts+make_interval(days=>30),aud,nowts,nowts,1)
   ON CONFLICT (issuer_id,keycloak_sid) DO NOTHING;
  SELECT f.* INTO fam FROM sbam.global_session_families f WHERE f.issuer_id=iss AND f.keycloak_sid=p_sid FOR SHARE;
 END IF;
 IF fam.principal_id <> pid OR fam.state <> 'ACTIVE' THEN
  RETURN QUERY SELECT 'DENY'::text,'admission_revoked'::text,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 SELECT s.* INTO os FROM sbam.operator_sessions s WHERE s.family_id=fam.family_id FOR UPDATE;
 IF NOT FOUND THEN
  INSERT INTO sbam.operator_sessions(family_id,principal_epoch,family_generation,initial_auth_at,last_interactive_at,revoked,created_at,updated_at)
   VALUES(fam.family_id,pr.principal_security_epoch,fam.family_generation,p_auth_time,nowts,false,nowts,nowts);
  SELECT s.* INTO os FROM sbam.operator_sessions s WHERE s.family_id=fam.family_id FOR UPDATE;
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
   UPDATE sbam.operator_sessions SET revoked=true,terminal_reason=why,updated_at=nowts WHERE family_id=os.family_id;
  END IF;
  RETURN QUERY SELECT 'DENY'::text,why,NULL::timestamptz,NULL::timestamptz; RETURN;
 END IF;
 IF p_human AND nowts - os.last_interactive_at >= make_interval(secs=>30) THEN
  UPDATE sbam.operator_sessions SET last_interactive_at=nowts,updated_at=nowts WHERE family_id=os.family_id;
  idle_at := nowts + make_interval(secs=>p_idle_seconds);
 END IF;
 RETURN QUERY SELECT 'ALLOW'::text,NULL::text,least(abs_at,idle_at),idle_at;
END $$;

CREATE FUNCTION bam_platform.operator_revoke_session_v1(p_issuer text, p_sid text)
RETURNS boolean LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE fam sbam.global_session_families%ROWTYPE; aud uuid; nowts timestamptz := clock_timestamp();
BEGIN
 IF p_issuer IS NULL OR p_sid IS NULL OR length(p_issuer)>2048 OR length(p_sid)>255 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 SELECT f.* INTO fam FROM sbam.global_session_families f JOIN sbam.identity_issuers i ON i.issuer_id=f.issuer_id
  WHERE i.issuer_uri=p_issuer AND f.keycloak_sid=p_sid FOR UPDATE OF f;
 IF NOT FOUND OR NOT EXISTS(SELECT 1 FROM sbam.operator_sessions WHERE family_id=fam.family_id) THEN RETURN false; END IF;
 IF fam.state='REVOKED' THEN RETURN true; END IF;
 aud := gen_random_uuid();
 INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id,at)
  VALUES(aud,fam.subject,'SESSION_FAMILY_REVOKED','session_family',fam.family_id::text,'operator',nowts);
 UPDATE sbam.global_session_families SET state='REVOKED',revoked_at=nowts,family_generation=family_generation+1,
  retain_until=greatest(retain_until,nowts),audit_id=aud,updated_at=nowts,row_version=row_version+1 WHERE family_id=fam.family_id;
 UPDATE sbam.operator_sessions SET revoked=true,terminal_reason='revoked',updated_at=nowts WHERE family_id=fam.family_id AND NOT revoked;
 RETURN true;
END $$;

CREATE FUNCTION bam_platform.operator_disable_principal_v1(p_target uuid, p_actor uuid, p_key text, p_reason text)
RETURNS bigint LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE aud uuid; epoch bigint; nowts timestamptz := clock_timestamp(); st text;
BEGIN
 IF p_target IS NULL OR p_actor IS NULL OR p_key IS NULL OR length(p_key) NOT BETWEEN 1 AND 100
  OR p_reason IS NULL OR length(p_reason) NOT BETWEEN 1 AND 200 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 IF NOT EXISTS(SELECT 1 FROM sbam.operator_grants WHERE principal_id=p_actor AND state='ACTIVE')
  OR (p_target = p_actor)
  OR (EXISTS(SELECT 1 FROM sbam.operator_grants WHERE principal_id=p_target AND state='ACTIVE') AND p_target = p_actor) THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 SELECT o.result_fingerprint INTO st FROM sbam.global_security_operations o
  WHERE o.principal_id=p_target AND o.operation_kind='DISABLE_PRINCIPAL' AND o.request_key=p_key;
 IF FOUND THEN RETURN (SELECT principal_security_epoch FROM sbam.global_principals WHERE principal_id=p_target); END IF;
 PERFORM 1 FROM sbam.global_principals WHERE principal_id=p_target FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023'; END IF;
 aud := gen_random_uuid();
 INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id,after,at)
  VALUES(aud,'operator:'||p_actor::text,'PRINCIPAL_DISABLED','principal',p_target::text,'operator',jsonb_build_object('reason',p_reason),nowts);
 UPDATE sbam.global_principals SET account_state='DISABLED',principal_security_epoch=principal_security_epoch+1,audit_id=aud,
  auth_valid_after=greatest(auth_valid_after,nowts),updated_at=nowts,row_version=row_version+1
  WHERE principal_id=p_target AND account_state='ACTIVE' RETURNING principal_security_epoch INTO epoch;
 IF epoch IS NULL THEN RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023'; END IF;
 INSERT INTO sbam.global_security_operations(operation_id,principal_id,operation_kind,request_key,intent_fingerprint,state,result_fingerprint,retain_until,audit_id,created_at,updated_at,row_version)
  VALUES(gen_random_uuid(),p_target,'DISABLE_PRINCIPAL',p_key,encode(sha256(convert_to('DISABLE:'||p_target::text||':'||p_key,'UTF8')),'hex'),
   'COMMITTED',encode(sha256(convert_to('epoch:'||epoch::text,'UTF8')),'hex'),nowts+make_interval(days=>365),aud,nowts,nowts,1);
 RETURN epoch;
END $$;

CREATE FUNCTION bam_platform.operator_reset_credentials_v1(p_target uuid, p_actor uuid, p_factor text, p_key text, p_reason text)
RETURNS bigint LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE aud uuid; epoch bigint; nowts timestamptz := clock_timestamp();
BEGIN
 IF p_target IS NULL OR p_actor IS NULL OR p_factor NOT IN ('PASSWORD','MFA','BOTH') OR p_key IS NULL OR length(p_key) NOT BETWEEN 1 AND 100
  OR p_reason IS NULL OR length(p_reason) NOT BETWEEN 1 AND 200 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 IF NOT EXISTS(SELECT 1 FROM sbam.operator_grants WHERE principal_id=p_actor AND state='ACTIVE') THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 -- break-glass: an operator's own credentials are reset only by a DIFFERENT operator
 IF p_target = p_actor AND EXISTS(SELECT 1 FROM sbam.operator_grants WHERE principal_id=p_target AND state='ACTIVE') THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 IF EXISTS(SELECT 1 FROM sbam.global_security_operations o WHERE o.principal_id=p_target AND o.operation_kind='REVOKE_ALL' AND o.request_key='reset:'||p_key) THEN
  RETURN (SELECT principal_security_epoch FROM sbam.global_principals WHERE principal_id=p_target);
 END IF;
 PERFORM 1 FROM sbam.global_principals WHERE principal_id=p_target AND account_state='ACTIVE' FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023'; END IF;
 aud := gen_random_uuid();
 INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id,after,at)
  VALUES(aud,'operator:'||p_actor::text,'CREDENTIAL_RESET_AUTHORIZED','principal',p_target::text,'operator',
         jsonb_build_object('factor',p_factor,'reason',p_reason),nowts);
 -- credential/MFA reset invalidates every prior authentication: bump epoch AND advance horizon.
 UPDATE sbam.global_principals SET principal_security_epoch=principal_security_epoch+1,audit_id=aud,
  auth_valid_after=greatest(auth_valid_after,nowts),updated_at=nowts,row_version=row_version+1
  WHERE principal_id=p_target RETURNING principal_security_epoch INTO epoch;
 INSERT INTO sbam.global_security_operations(operation_id,principal_id,operation_kind,request_key,intent_fingerprint,state,result_fingerprint,retain_until,audit_id,created_at,updated_at,row_version)
  VALUES(gen_random_uuid(),p_target,'REVOKE_ALL','reset:'||p_key,encode(sha256(convert_to('RESET:'||p_factor||':'||p_target::text||':'||p_key,'UTF8')),'hex'),
   'COMMITTED',encode(sha256(convert_to('epoch:'||epoch::text,'UTF8')),'hex'),nowts+make_interval(days=>365),aud,nowts,nowts,1);
 RETURN epoch;
END $$;
"""

_OWNERSHIP = tuple(f"ALTER FUNCTION {s} OWNER TO {OWNER}" for s in OPERATOR_SIGNATURES) + tuple(
    f"REVOKE ALL ON FUNCTION {s} FROM PUBLIC" for s in OPERATOR_SIGNATURES
)


def operator_ddl() -> tuple[str, ...]:
    """Run after `platform_ddl()`. The owner already has BYPASSRLS; it needs these table privileges."""
    return (
        f"GRANT SELECT, INSERT, UPDATE ON sbam.identity_issuers, sbam.global_principals, sbam.principal_identities, "
        f"sbam.global_session_families, sbam.global_security_operations, sbam.operator_grants, sbam.operator_sessions TO {OWNER}",
        ROUTINES_SQL,
        *_OWNERSHIP,
    )


def operator_grants(
    login: str, signatures: tuple[str, ...] = OPERATOR_SIGNATURES
) -> tuple[str, ...]:
    return (
        f"GRANT USAGE ON SCHEMA bam_platform TO {login}",
        *(f"GRANT EXECUTE ON FUNCTION {s} TO {login}" for s in signatures),
    )
