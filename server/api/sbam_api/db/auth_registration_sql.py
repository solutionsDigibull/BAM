"""Disabled verified-ceremony family registration for an EXISTING approved principal.

Does not provision/merge accounts, activate issuer/identity, verify JWTs or issue a lease.
No imports install this function; there are no caller grants. Trusted verifier ingress
and an exact active-root credential receipt remain mandatory for future integration.
"""

REGISTRATION_SIGNATURE = (
    "bam_auth.register_family_v1(uuid,bigint,text,oid,text,uuid,uuid,uuid,text,text,text,"
    "bigint,bigint,timestamptz,text,timestamptz,timestamptz,uuid,timestamptz,bigint,text)"
)

REGISTRATION_SQL = r"""

CREATE FUNCTION bam_auth.register_family_v1(
 p_tenant uuid,p_credential_generation bigint,p_login text,p_role_oid oid,p_database text,
 p_issuer uuid,p_principal uuid,p_family uuid,p_issuer_uri text,p_subject text,p_sid text,
 p_principal_epoch bigint,p_family_generation bigint,p_permit_until timestamptz,
 p_proof_digest text,p_auth_at timestamptz,p_proof_until timestamptz,p_audit uuid,
 p_retain_until timestamptz,p_config_version bigint,p_client_policy_ref text)
RETURNS TABLE(family_id uuid,audit_id uuid,result_kind text,family_generation bigint)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
DECLARE credential record; issuer_row record; principal_row record;
 identity_row record; family_row record; checked_clock timestamptz; mutation_clock timestamptz;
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
 -- Fixed issuer -> principal -> exact binding -> family order. These row-column
 -- reads are fresh under each SHARE lock, not cached application ORM objects.
 SELECT i.issuer_id,i.issuer_uri,i.lifecycle,i.retired_at,i.config_version,i.client_policy_ref
 INTO issuer_row FROM sbam.identity_issuers i WHERE i.issuer_id=p_issuer FOR SHARE;
 IF NOT FOUND OR issuer_row.issuer_uri IS DISTINCT FROM p_issuer_uri
  OR issuer_row.lifecycle IS DISTINCT FROM 'ACTIVE'::text OR issuer_row.retired_at IS NOT NULL
  OR issuer_row.config_version IS DISTINCT FROM p_config_version
  OR issuer_row.client_policy_ref IS DISTINCT FROM p_client_policy_ref THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 SELECT p.principal_id,p.account_state,p.principal_security_epoch
 INTO principal_row FROM sbam.global_principals p WHERE p.principal_id=p_principal FOR UPDATE;
 IF NOT FOUND OR principal_row.account_state IS DISTINCT FROM 'ACTIVE'::text
  OR principal_row.principal_security_epoch IS DISTINCT FROM p_principal_epoch THEN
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
 -- Registration accepts only a bounded active ceremony already cryptographically
 -- verified by the narrowly privileged component against this exact issuer policy.
 checked_clock := clock_timestamp();
 IF p_family_generation IS DISTINCT FROM 1::bigint OR p_audit IS NULL
  OR p_audit='00000000-0000-0000-0000-000000000000'::uuid
  OR p_proof_digest IS NULL OR p_proof_digest !~ '^[0-9a-f]{64}$'
  OR p_config_version IS NULL OR p_config_version<1
  OR p_auth_at IS NULL OR NOT isfinite(p_auth_at)
  OR p_proof_until IS NULL OR NOT isfinite(p_proof_until)
  OR p_retain_until IS NULL OR NOT isfinite(p_retain_until)
  OR p_auth_at>checked_clock OR p_auth_at<checked_clock-interval '60 seconds'
  OR p_proof_until<=checked_clock OR p_proof_until>checked_clock+interval '60 seconds'
  OR p_retain_until<p_proof_until
  OR checked_clock<credential.checked_at OR checked_clock<identity_row.verified_at
  OR checked_clock>=credential.binding_valid_until OR checked_clock>=p_permit_until THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 mutation_clock := checked_clock;
 -- Principal UPDATE serializes registration with revoke-all, disable and sibling
 -- registrations for this principal. Never adopt an existing family by sid alone.
 SELECT f.* INTO family_row FROM sbam.global_session_families f
 WHERE f.family_id=p_family AND f.principal_id=p_principal FOR SHARE;
 IF FOUND THEN
  IF family_row.issuer_id IS DISTINCT FROM p_issuer OR family_row.subject IS DISTINCT FROM p_subject
   OR family_row.keycloak_sid IS DISTINCT FROM p_sid OR family_row.state IS DISTINCT FROM 'ACTIVE'
   OR family_row.revoked_at IS NOT NULL OR family_row.family_generation IS DISTINCT FROM 1::bigint
   OR family_row.audit_id IS DISTINCT FROM p_audit
   OR family_row.retain_until IS DISTINCT FROM p_retain_until
   OR NOT EXISTS(SELECT 1 FROM sbam.audit_log a WHERE a.id=p_audit
    AND a.actor_id=p_principal::text AND a.action='register_session_family'
    AND a.entity_type='global_session_family' AND a.entity_id=p_family::text
    AND a.after->>'proof_digest'=p_proof_digest
    AND a.after->>'auth_epoch'=extract(epoch FROM p_auth_at)::text
    AND a.after->>'issuer_config'=p_config_version::text
    AND a.after->>'client_policy'=p_client_policy_ref) THEN
   RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
  END IF;
  checked_clock := clock_timestamp();
  IF checked_clock<mutation_clock OR p_auth_at<checked_clock-interval '60 seconds'
   OR checked_clock>=p_proof_until
   OR checked_clock>=p_permit_until OR checked_clock>=credential.binding_valid_until THEN
   RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
  END IF;
  RETURN QUERY SELECT p_family,p_audit,'REPLAY'::text,1::bigint;
  RETURN;
 END IF;
 INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,
  before,after,correlation_id,idempotency_key,at)
 VALUES(p_audit,NULL,p_principal::text,'register_session_family','global_session_family',
  p_family::text,NULL,jsonb_build_object('proof_digest',p_proof_digest,
   'auth_epoch',extract(epoch FROM p_auth_at)::text,'issuer_config',p_config_version::text,
   'client_policy',p_client_policy_ref),p_family::text,p_family::text,checked_clock);
 INSERT INTO sbam.global_session_families(family_id,issuer_id,subject,principal_id,
  keycloak_sid,family_generation,state,first_observed_at,revoked_at,retain_until,audit_id,
  row_version,created_at,updated_at)
 VALUES(p_family,p_issuer,p_subject,p_principal,p_sid,1,'ACTIVE',checked_clock,NULL,
  p_retain_until,p_audit,1,checked_clock,checked_clock);
 checked_clock := clock_timestamp();
 IF checked_clock<mutation_clock OR p_auth_at<checked_clock-interval '60 seconds'
   OR checked_clock>=p_proof_until
  OR checked_clock>=p_permit_until OR checked_clock>=credential.binding_valid_until THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 RETURN QUERY SELECT p_family,p_audit,'STAGED'::text,1::bigint;
EXCEPTION WHEN unique_violation OR check_violation OR foreign_key_violation
 OR numeric_value_out_of_range THEN
 RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
END $$;
ALTER FUNCTION bam_auth.register_family_v1(
 uuid,bigint,text,oid,text,uuid,uuid,uuid,text,text,text,bigint,bigint,timestamptz,
 text,timestamptz,timestamptz,uuid,timestamptz,bigint,text) OWNER TO bam_auth_owner;
REVOKE ALL ON FUNCTION bam_auth.register_family_v1(
 uuid,bigint,text,oid,text,uuid,uuid,uuid,text,text,text,bigint,bigint,timestamptz,
 text,timestamptz,timestamptz,uuid,timestamptz,bigint,text) FROM PUBLIC;
"""


def registration_ddl() -> tuple[str, ...]:
    """Limited routine owner prerequisites; no runtime installation or EXECUTE."""
    return (
        "GRANT USAGE ON SCHEMA sbam TO bam_auth_owner",
        *(
            f"GRANT SELECT,UPDATE(row_version) ON sbam.{table} TO bam_auth_owner"
            for table in ("identity_issuers", "global_principals", "principal_identities")
        ),
        "GRANT SELECT,INSERT,UPDATE(row_version) ON sbam.global_session_families TO bam_auth_owner",
        "GRANT SELECT(id,actor_id,action,entity_type,entity_id,after),INSERT ON "
        "sbam.audit_log TO bam_auth_owner",
        REGISTRATION_SQL,
    )
