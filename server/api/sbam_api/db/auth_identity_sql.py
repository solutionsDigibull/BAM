"""Frozen credential-first R0 SQL guard, disabled until exact owner/ACL qualification.

No actor authorization, enrollment, install, caller grants or transaction control.
"""

IDENTITY_SIGNATURE = (
    "bam_auth.lock_identity_v1(uuid,bigint,text,oid,text,uuid,uuid,uuid,text,text,text,"
    "bigint,bigint,timestamptz)"
)

IDENTITY_SQL = r"""
CREATE FUNCTION bam_auth.lock_identity_v1(
 p_tenant uuid,p_credential_generation bigint,p_login text,p_role_oid oid,p_database text,
 p_issuer uuid,p_principal uuid,p_family uuid,p_issuer_uri text,p_subject text,p_sid text,
 p_principal_epoch bigint,p_family_generation bigint,p_permit_until timestamptz)
RETURNS TABLE(issuer_id uuid,principal_id uuid,family_id uuid,
 principal_epoch bigint,family_generation bigint,backend_pid integer,transaction_id xid8,
 checked_at timestamptz,valid_until timestamptz)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
DECLARE credential record; issuer_row record; principal_row record;
 identity_row record; family_row record; checked_clock timestamptz;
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
 SELECT i.issuer_id,i.issuer_uri,i.lifecycle,i.retired_at
 INTO issuer_row FROM sbam.identity_issuers i WHERE i.issuer_id=p_issuer FOR SHARE;
 IF NOT FOUND OR issuer_row.issuer_uri IS DISTINCT FROM p_issuer_uri
  OR issuer_row.lifecycle IS DISTINCT FROM 'ACTIVE'::text OR issuer_row.retired_at IS NOT NULL THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 SELECT p.principal_id,p.account_state,p.principal_security_epoch
 INTO principal_row FROM sbam.global_principals p WHERE p.principal_id=p_principal FOR SHARE;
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
 SELECT f.principal_id,f.issuer_id,f.subject,f.keycloak_sid,f.state,f.family_generation,
  f.first_observed_at,f.revoked_at
 INTO family_row FROM sbam.global_session_families f WHERE f.family_id=p_family FOR SHARE;
 IF NOT FOUND OR family_row.principal_id IS DISTINCT FROM p_principal
  OR family_row.issuer_id IS DISTINCT FROM p_issuer
  OR family_row.subject IS DISTINCT FROM p_subject OR family_row.keycloak_sid IS DISTINCT FROM p_sid
  OR family_row.state IS DISTINCT FROM 'ACTIVE'::text OR family_row.revoked_at IS NOT NULL
  OR family_row.family_generation IS DISTINCT FROM p_family_generation
  OR NOT isfinite(family_row.first_observed_at) THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 checked_clock := clock_timestamp();
 IF checked_clock < credential.checked_at OR checked_clock < identity_row.verified_at
  OR checked_clock < family_row.first_observed_at
  OR checked_clock >= credential.binding_valid_until OR checked_clock >= p_permit_until THEN
  RAISE EXCEPTION 'authentication identity authority unavailable' USING ERRCODE='28000';
 END IF;
 RETURN QUERY SELECT p_issuer,p_principal,p_family,p_principal_epoch,p_family_generation,
  credential.backend_pid,credential.transaction_id,checked_clock,
  LEAST(credential.binding_valid_until,p_permit_until);
END $$;
ALTER FUNCTION bam_auth.lock_identity_v1(
 uuid,bigint,text,oid,text,uuid,uuid,uuid,text,text,text,bigint,bigint,timestamptz)
 OWNER TO bam_auth_owner;
REVOKE ALL ON FUNCTION bam_auth.lock_identity_v1(
 uuid,bigint,text,oid,text,uuid,uuid,uuid,text,text,text,bigint,bigint,timestamptz) FROM PUBLIC;
"""


def identity_ddl() -> tuple[str, ...]:
    """Owner-only prerequisites and function body, no runtime EXECUTE grants.

    PostgreSQL locking SELECT needs UPDATE privilege as well as SELECT. Grant the
    limited routine OWNER a single non-key column, never the authenticated caller.
    Triggers still enforce owner writes; this is not a registration/revoke entry.
    """
    return (
        "GRANT USAGE ON SCHEMA sbam TO bam_auth_owner",
        *(
            f"GRANT SELECT,UPDATE(row_version) ON sbam.{table} TO bam_auth_owner"
            for table in (
                "identity_issuers",
                "global_principals",
                "principal_identities",
                "global_session_families",
            )
        ),
        IDENTITY_SQL,
    )
