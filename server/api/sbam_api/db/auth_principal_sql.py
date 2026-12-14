"""Disabled verified-self principal epoch/disable SQL; not an operator-target API.

Only an exact reviewed authentication/recovery component may receive EXECUTE. Its
verified subject MUST own the exact family/identity in this command. This cannot
replace an administrator's independently authorized cross-principal disable path.
"""

PRINCIPAL_SIGNATURE = (
    "bam_auth.revoke_principal_v1(uuid,bigint,text,oid,text,uuid,uuid,uuid,text,text,text,"
    "bigint,bigint,timestamptz,uuid,uuid,text,timestamptz,text)"
)

PRINCIPAL_SQL = r"""


CREATE FUNCTION bam_auth.revoke_principal_v1(
 p_tenant uuid,p_credential_generation bigint,p_login text,p_role_oid oid,p_database text,
 p_issuer uuid,p_principal uuid,p_family uuid,p_issuer_uri text,p_subject text,p_sid text,
 p_principal_epoch bigint,p_family_generation bigint,p_permit_until timestamptz,
 p_operation uuid,p_audit uuid,p_request_key text,p_retain_until timestamptz,p_action text)
RETURNS TABLE(operation_id uuid,audit_id uuid,result_kind text,principal_epoch bigint)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
DECLARE credential record; issuer_row record; principal_row record;
 identity_row record; family_row record; checked_clock timestamptz;
 prior record; intent text; result_hash text; mutation_clock timestamptz;
BEGIN
 -- This entry is called once BEFORE R0/R2-R9, never to reacquire C0 below later locks.
 SELECT * INTO credential FROM bam_auth.assert_credential_v1(
  p_tenant,p_credential_generation,p_login,p_role_oid,p_database);
 IF p_issuer IS NULL OR p_principal IS NULL OR p_family IS NULL
  OR p_issuer='00000000-0000-0000-0000-000000000000'::uuid
  OR p_principal='00000000-0000-0000-0000-000000000000'::uuid
  OR p_family='00000000-0000-0000-0000-000000000000'::uuid
  OR p_issuer_uri IS NULL OR length(p_issuer_uri) NOT BETWEEN 1 AND 2048
  OR p_subject IS NULL OR length(p_subject) NOT BETWEEN 1 AND 255
  OR p_sid IS NULL OR length(p_sid) NOT BETWEEN 1 AND 255
  OR p_principal_epoch IS NULL OR p_principal_epoch < 1
  OR p_family_generation IS NULL OR p_family_generation < 1
  OR p_permit_until IS NULL OR NOT isfinite(p_permit_until) THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 checked_clock := clock_timestamp();
 IF checked_clock < credential.checked_at OR checked_clock >= credential.binding_valid_until
  OR p_permit_until <= checked_clock OR p_permit_until > checked_clock + interval '60 seconds' THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 -- Principal UPDATE serializes epoch transitions and same-principal journals.
 -- Fixed issuer -> principal -> exact binding -> family order. These row-column
 -- reads are fresh under each SHARE lock, not cached application ORM objects.
 SELECT i.issuer_id,i.issuer_uri,i.lifecycle,i.retired_at
 INTO issuer_row FROM sbam.identity_issuers i WHERE i.issuer_id=p_issuer FOR SHARE;
 IF NOT FOUND OR issuer_row.issuer_uri IS DISTINCT FROM p_issuer_uri
  OR issuer_row.lifecycle IS DISTINCT FROM 'ACTIVE'::text OR issuer_row.retired_at IS NOT NULL THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 SELECT p.principal_id,p.account_state,p.principal_security_epoch
 INTO principal_row FROM sbam.global_principals p WHERE p.principal_id=p_principal FOR UPDATE;
 IF NOT FOUND THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 SELECT i.principal_id,i.binding_state,i.verified_at,i.evidence_ref,i.retired_at
 INTO identity_row FROM sbam.principal_identities i
 WHERE i.issuer_id=p_issuer AND i.subject=p_subject FOR SHARE;
 IF NOT FOUND OR identity_row.principal_id IS DISTINCT FROM p_principal
  OR identity_row.binding_state IS DISTINCT FROM 'ACTIVE'::text
  OR identity_row.verified_at IS NULL OR NOT isfinite(identity_row.verified_at)
  OR identity_row.evidence_ref IS NULL OR length(identity_row.evidence_ref)=0
  OR identity_row.retired_at IS NOT NULL THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 SELECT f.principal_id,f.issuer_id,f.subject,f.keycloak_sid,f.state,f.family_generation,
  f.first_observed_at,f.revoked_at,f.retain_until
 INTO family_row FROM sbam.global_session_families f WHERE f.family_id=p_family FOR SHARE;
 IF NOT FOUND OR family_row.principal_id IS DISTINCT FROM p_principal
  OR family_row.issuer_id IS DISTINCT FROM p_issuer
  OR family_row.subject IS DISTINCT FROM p_subject OR family_row.keycloak_sid IS DISTINCT FROM p_sid
  OR NOT isfinite(family_row.first_observed_at)
  OR family_row.state IS DISTINCT FROM 'ACTIVE' OR family_row.revoked_at IS NOT NULL
  OR family_row.family_generation IS DISTINCT FROM p_family_generation THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 checked_clock := clock_timestamp();
 IF checked_clock < credential.checked_at OR checked_clock < identity_row.verified_at
  OR checked_clock < family_row.first_observed_at
  OR checked_clock >= credential.binding_valid_until OR checked_clock >= p_permit_until THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 -- UUIDs are server-issued by the trusted auth component, not URL actor credentials.
 IF p_action IS NULL OR p_action NOT IN ('REVOKE_ALL','DISABLE_PRINCIPAL')
  OR p_principal_epoch=9223372036854775807
  OR p_operation IS NULL OR p_audit IS NULL
  OR p_operation='00000000-0000-0000-0000-000000000000'::uuid
  OR p_audit='00000000-0000-0000-0000-000000000000'::uuid
  OR p_request_key IS NULL OR octet_length(p_request_key) NOT BETWEEN 1 AND 200
  OR p_retain_until IS NULL OR NOT isfinite(p_retain_until)
  OR p_retain_until < checked_clock THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 -- Epoch numeric encoding avoids caller timezone affecting replay identity.
 intent := encode(sha256(convert_to(jsonb_build_array(
  p_issuer,p_principal,p_family,p_issuer_uri,p_subject,p_sid,
  p_principal_epoch,p_family_generation,p_action,
  extract(epoch FROM p_retain_until))::text,'UTF8')),'hex');
 SELECT o.* INTO prior FROM sbam.global_security_operations o
 WHERE o.principal_id=p_principal AND o.operation_kind=p_action
  AND o.request_key=p_request_key;
 IF FOUND THEN
  IF prior.intent_fingerprint IS DISTINCT FROM intent
   OR prior.operation_id IS DISTINCT FROM p_operation OR prior.audit_id IS DISTINCT FROM p_audit
   OR prior.family_id IS NOT NULL OR prior.state IS DISTINCT FROM 'COMMITTED'
   OR principal_row.principal_security_epoch IS DISTINCT FROM p_principal_epoch+1
   OR principal_row.account_state IS DISTINCT FROM
      (CASE WHEN p_action='DISABLE_PRINCIPAL' THEN 'DISABLED' ELSE 'ACTIVE' END) THEN
   RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
  END IF;
  RETURN QUERY SELECT prior.operation_id,prior.audit_id,'REPLAY'::text,
   principal_row.principal_security_epoch;
  RETURN;
 END IF;
 IF principal_row.account_state IS DISTINCT FROM 'ACTIVE'
  OR principal_row.principal_security_epoch IS DISTINCT FROM p_principal_epoch THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 mutation_clock := checked_clock;
 result_hash := encode(sha256(convert_to(jsonb_build_array(
  p_principal,p_principal_epoch+1,p_action)::text,'UTF8')),'hex');
 INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,
  before,after,correlation_id,idempotency_key,at)
 VALUES(p_audit,NULL,p_principal::text,lower(p_action),'global_principal',
  p_principal::text,jsonb_build_object('epoch',p_principal_epoch,'state','ACTIVE'),
  jsonb_build_object('epoch',p_principal_epoch+1,'state',
   CASE WHEN p_action='DISABLE_PRINCIPAL' THEN 'DISABLED' ELSE 'ACTIVE' END),
  p_operation::text,p_request_key,checked_clock);
 UPDATE sbam.global_principals SET principal_security_epoch=p_principal_epoch+1,
  account_state=CASE WHEN p_action='DISABLE_PRINCIPAL' THEN 'DISABLED' ELSE 'ACTIVE' END,
  row_version=row_version+1,updated_at=checked_clock,audit_id=p_audit
  WHERE principal_id=p_principal;
 INSERT INTO sbam.global_security_operations(operation_id,principal_id,family_id,
  operation_kind,request_key,intent_fingerprint,state,result_fingerprint,
  retain_until,audit_id,row_version,created_at,updated_at)
 VALUES(p_operation,p_principal,NULL,p_action,p_request_key,intent,
  'COMMITTED',result_hash,GREATEST(family_row.retain_until,p_retain_until,checked_clock),
  p_audit,1,checked_clock,checked_clock);
 checked_clock := clock_timestamp();
 IF checked_clock < mutation_clock OR checked_clock >= credential.binding_valid_until
  OR checked_clock >= p_permit_until THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 -- STAGED is not a commit acknowledgement; caller retains the exact root transaction.
 RETURN QUERY SELECT p_operation,p_audit,'STAGED'::text,p_principal_epoch+1;
EXCEPTION WHEN unique_violation OR check_violation OR foreign_key_violation
 OR numeric_value_out_of_range THEN
 RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
END $$;
ALTER FUNCTION bam_auth.revoke_principal_v1(
 uuid,bigint,text,oid,text,uuid,uuid,uuid,text,text,text,bigint,bigint,timestamptz,
 uuid,uuid,text,timestamptz,text) OWNER TO bam_auth_owner;
REVOKE ALL ON FUNCTION bam_auth.revoke_principal_v1(
 uuid,bigint,text,oid,text,uuid,uuid,uuid,text,text,text,bigint,bigint,timestamptz,
 uuid,uuid,text,timestamptz,text) FROM PUBLIC;
"""


def principal_ddl() -> tuple[str, ...]:
    """Only limited routine-owner privileges; no installation or caller grants."""
    return (
        "GRANT USAGE ON SCHEMA sbam TO bam_auth_owner",
        *(
            f"GRANT SELECT,UPDATE(row_version) ON sbam.{table} TO bam_auth_owner"
            for table in ("identity_issuers", "principal_identities", "global_session_families")
        ),
        "GRANT SELECT,UPDATE(principal_security_epoch,account_state,row_version,"
        "updated_at,audit_id) ON sbam.global_principals TO bam_auth_owner",
        "GRANT SELECT,INSERT ON sbam.global_security_operations TO bam_auth_owner",
        "GRANT INSERT ON sbam.audit_log TO bam_auth_owner",
        PRINCIPAL_SQL,
    )
