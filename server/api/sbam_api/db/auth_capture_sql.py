# ruff: noqa: E501
"""Reviewed READ routine that returns the CURRENT admission's central capture for the caller's own
tenant session, so a request can build `CentralCapture`/`Binding` for the joined-command adapter
WITHOUT granting the restricted tenant principal raw reads of the issuer/principal/family tables
(AUTH-SEL-2 #3). It is a `SECURITY DEFINER` function owned by `bam_auth_owner`, installed on top of an
existing central authority, and EXECUTE is granted to the COMMAND runtime group only.

It re-derives the tenant from the caller's own fixed-LOGIN binding (`caller_tenant_v1`), then returns
the capture ONLY when the session is still fully current under the same invariants `admit_session_v1`
checks: issuer ACTIVE, admission not revoked and captured at the live principal epoch, family ACTIVE
at the captured generation, tenant binding ACTIVE at the captured revision, lease not revoked. Any
mismatch raises `authority refused` (SBAUT): the capture is never stale.

LOCK ORDER: only R0/R1 (issuer, principal, family) are locked FOR SHARE here, to COMMIT, so the
joined command keeps the approved order Tenant -> Project -> User -> binding -> admission -> lease.
The admission/binding/lease rows are only READ here (a capture, not a hold); the customer authority
guard and the session reader re-verify them under their own locks in the same transaction.
"""

OWNER = "bam_auth_owner"
CAPTURE_SIGNATURE = "bam_auth.admission_capture_v1(text,text,text,uuid)"

CAPTURE_SQL = r"""
CREATE FUNCTION bam_auth.admission_capture_v1(p_issuer text, p_subject text, p_sid text, p_user_id uuid)
RETURNS TABLE(issuer_id uuid, principal_id uuid, family_id uuid, principal_epoch bigint,
 family_generation bigint, tenant_binding_revision bigint, lease_id uuid, client_id text,
 grant_version bigint)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; iss sbam.identity_issuers%ROWTYPE; princ sbam.global_principals%ROWTYPE;
 fam sbam.global_session_families%ROWTYPE; bnd sbam.tenant_principal_bindings%ROWTYPE;
 adm sbam.customer_session_admissions%ROWTYPE; lse sbam.customer_session_leases%ROWTYPE;
BEGIN
 IF p_issuer IS NULL OR p_subject IS NULL OR p_sid IS NULL OR p_user_id IS NULL
  OR length(p_issuer) NOT BETWEEN 1 AND 2048 OR length(p_subject) NOT BETWEEN 1 AND 255
  OR length(p_sid) NOT BETWEEN 1 AND 255 THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 t := bam_auth.caller_tenant_v1();
 SELECT i.* INTO iss FROM sbam.identity_issuers i
  WHERE i.issuer_uri=p_issuer AND i.lifecycle='ACTIVE' FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;
 SELECT a.* INTO adm FROM sbam.customer_session_admissions a
  WHERE a.tenant_id=t AND a.issuer=p_issuer AND a.subject=p_subject AND a.keycloak_sid=p_sid
    AND a.actor_id=p_user_id AND a.deleted_at IS NULL;
 IF NOT FOUND OR adm.revoked THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;
 SELECT g.* INTO princ FROM sbam.global_principals g WHERE g.principal_id=adm.principal_id FOR SHARE;
 IF NOT FOUND OR princ.account_state <> 'ACTIVE'
  OR princ.principal_security_epoch <> adm.principal_security_epoch THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 SELECT f.* INTO fam FROM sbam.global_session_families f WHERE f.family_id=adm.family_id FOR SHARE;
 IF NOT FOUND OR fam.state <> 'ACTIVE' OR fam.family_generation <> adm.family_generation THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 SELECT b.* INTO bnd FROM sbam.tenant_principal_bindings b
  WHERE b.tenant_id=t AND b.user_id=p_user_id;
 IF NOT FOUND OR bnd.binding_state <> 'ACTIVE' OR bnd.binding_revision <> adm.tenant_binding_revision THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 SELECT l.* INTO lse FROM sbam.customer_session_leases l
  WHERE l.tenant_id=t AND l.admission_id=adm.id AND l.context_key='tenant' AND l.deleted_at IS NULL;
 IF NOT FOUND OR lse.revoked THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;
 IF clock_timestamp() >= LEAST(lse.initial_auth_at + make_interval(secs=>lse.absolute_seconds),
   lse.last_interactive_at + make_interval(secs=>lse.idle_seconds)) THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';  -- expired lease: same rule as admit
 END IF;
 RETURN QUERY SELECT iss.issuer_id, adm.principal_id, adm.family_id,
  adm.principal_security_epoch, adm.family_generation, adm.tenant_binding_revision,
  lse.id, lse.client_id::text, lse.grant_epoch::bigint;
END $$;
ALTER FUNCTION bam_auth.admission_capture_v1(text,text,text,uuid) OWNER TO bam_auth_owner;
REVOKE ALL ON FUNCTION bam_auth.admission_capture_v1(text,text,text,uuid) FROM PUBLIC;
"""


def capture_ddl() -> tuple[str, ...]:
    """The CREATE FUNCTION recipe only; the schema/owner already exist from the central authority."""
    return (CAPTURE_SQL,)
