"""Disabled read-admission SQL. Never enrolls, extends activity or authorizes later work.

Only a trusted human-verification component may eventually receive exact EXECUTE.
The caller must hold one root through all protected reads and response commit. A result
is STAGED, not a standalone capability or acknowledged commit. No installer or grants.
"""

ADMISSION_SIGNATURE = (
    "bam_auth.admit_session_v1(uuid,bigint,text,oid,text,uuid,uuid,uuid,text,text,text,"
    "bigint,bigint,timestamptz,uuid,uuid,uuid,text,bigint,bigint,text,bigint,text,text[],"
    "uuid,uuid,timestamptz,timestamptz,integer)"
)

ADMISSION_SQL = r"""
CREATE FUNCTION bam_auth.admit_session_v1(
 p_tenant uuid,p_credential_generation bigint,p_login text,p_role_oid oid,p_database text,
 p_issuer uuid,p_principal uuid,p_family uuid,p_issuer_uri text,p_subject text,p_sid text,
 p_principal_epoch bigint,p_family_generation bigint,p_permit_until timestamptz,
 p_actor uuid,p_project uuid,p_lease uuid,p_client text,p_binding_revision bigint,
 p_grant_epoch bigint,p_deployment text,p_recovery_generation bigint,p_required_role text,
 p_verified_roles text[],p_operation uuid,p_audit uuid,p_retain_until timestamptz,
 p_source_until timestamptz,p_assurance integer)
RETURNS TABLE(outcome text,reason text,lease_revision bigint,expires_at timestamptz,
 backend_pid integer,transaction_id xid8,valid_until timestamptz)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE identity_receipt record; tenant_row record; project_row record; actor_row record;
 binding_row record; epoch_row record; admission_row record; lease_row record; prior record;
 checked_clock timestamptz; mutation_clock timestamptz; original_expiry timestamptz;
 effective_expiry timestamptz; deny text; context_name text; fp text; n integer;
 cap_idle integer; cap_absolute integer; cap_token integer; cap_step integer;
 revision bigint;
BEGIN
 -- All C0/R0 acquisition precedes tenant/project/user/session locks.
 SELECT * INTO identity_receipt FROM bam_auth.lock_identity_v1(
  p_tenant,p_credential_generation,p_login,p_role_oid,p_database,p_issuer,p_principal,
  p_family,p_issuer_uri,p_subject,p_sid,p_principal_epoch,p_family_generation,p_permit_until);
 IF p_actor IS NULL OR p_lease IS NULL OR p_operation IS NULL OR p_audit IS NULL
  OR p_actor='00000000-0000-0000-0000-000000000000'::uuid
  OR p_lease='00000000-0000-0000-0000-000000000000'::uuid
  OR p_operation='00000000-0000-0000-0000-000000000000'::uuid
  OR p_audit='00000000-0000-0000-0000-000000000000'::uuid
  OR p_client IS NULL OR length(p_client) NOT BETWEEN 1 AND 255
  OR p_binding_revision IS NULL OR p_binding_revision<1
  OR p_grant_epoch IS NULL OR p_grant_epoch<1
  OR p_recovery_generation IS NULL OR p_recovery_generation<1
  OR p_deployment IS NULL OR length(p_deployment) NOT BETWEEN 1 AND 255
  OR p_required_role IS NULL OR p_required_role NOT IN ('sbam-fde','sbam-admin')
  OR p_assurance IS NULL OR p_assurance<1
  OR (p_required_role='sbam-admin' AND p_assurance<2)
  OR p_verified_roles IS NULL OR cardinality(p_verified_roles) NOT BETWEEN 1 AND 16
  OR (p_required_role=ANY(p_verified_roles)) IS NOT TRUE
  OR array_position(p_verified_roles,NULL) IS NOT NULL
  OR p_source_until IS NULL OR NOT isfinite(p_source_until)
  OR p_retain_until IS NULL OR NOT isfinite(p_retain_until) THEN
  RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
 END IF;
 SELECT t.status INTO tenant_row FROM sbam.tenants t WHERE t.id=p_tenant FOR SHARE;
 IF NOT FOUND OR tenant_row.status IS DISTINCT FROM 'ACTIVE' THEN
  RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
 END IF;
 IF p_project IS NOT NULL THEN
  SELECT p.status,p.deleted_at INTO project_row FROM sbam.projects p
   WHERE p.tenant_id=p_tenant AND p.id=p_project FOR SHARE;
  IF NOT FOUND
  OR project_row.status IS DISTINCT FROM 'ACTIVE'
  OR project_row.deleted_at IS NOT NULL THEN
   RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
  END IF;
 END IF;
 -- Strong mode up front serializes per-actor receipt arbitration, even unknown leases.
 SELECT u.status,u.keycloak_sub,u.portal_roles,u.deleted_at INTO actor_row FROM sbam.users u
  WHERE u.tenant_id=p_tenant AND u.id=p_actor FOR UPDATE;
 IF NOT FOUND OR actor_row.status IS DISTINCT FROM 'ACTIVE' OR actor_row.deleted_at IS NOT NULL
  OR actor_row.keycloak_sub IS DISTINCT FROM p_subject
  OR (p_required_role=ANY(actor_row.portal_roles)) IS NOT TRUE THEN
  RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
 END IF;
 SELECT count(*) INTO n FROM sbam.tenant_principal_bindings b
  WHERE b.tenant_id=p_tenant AND b.principal_id=p_principal;
 IF n<>1 THEN
  RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
 END IF;
 SELECT b.user_id,b.binding_state,b.binding_revision INTO STRICT binding_row
  FROM sbam.tenant_principal_bindings b WHERE b.tenant_id=p_tenant
   AND b.principal_id=p_principal FOR SHARE;
 IF NOT FOUND OR binding_row.user_id IS DISTINCT FROM p_actor
  OR binding_row.binding_state IS DISTINCT FROM 'ACTIVE'
  OR binding_row.binding_revision IS DISTINCT FROM p_binding_revision THEN
  RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
 END IF;
 SELECT e.security_epoch,e.deleted_at INTO epoch_row FROM sbam.customer_security_epochs e
  WHERE e.tenant_id=p_tenant AND e.actor_id=p_actor FOR SHARE;
 IF NOT FOUND OR epoch_row.deleted_at IS NOT NULL
  OR epoch_row.security_epoch IS DISTINCT FROM p_grant_epoch THEN
  RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
 END IF;
 IF p_project IS NOT NULL AND p_required_role='sbam-fde' THEN
  PERFORM 1 FROM sbam.project_members m WHERE m.tenant_id=p_tenant AND m.project_id=p_project
   AND m.user_id=p_actor AND m.role='FDE' AND m.deleted_at IS NULL FOR SHARE;
  IF NOT FOUND THEN
   RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
  END IF;
 END IF;
 cap_idle:=1800; cap_absolute:=43200; cap_token:=300; cap_step:=300;
 IF 'sbam-admin'=ANY(actor_row.portal_roles) AND 'sbam-admin'=ANY(p_verified_roles) THEN
  cap_idle:=600; cap_absolute:=28800; cap_token:=120; cap_step:=120;
 END IF;
 context_name:=CASE WHEN p_project IS NULL THEN 'tenant' ELSE 'project:'||p_project::text END;
 SELECT a.* INTO admission_row FROM sbam.customer_session_admissions a
  WHERE a.tenant_id=p_tenant AND a.actor_id=p_actor AND a.issuer=p_issuer_uri
   AND a.subject=p_subject AND a.keycloak_sid=p_sid AND a.deleted_at IS NULL FOR SHARE;
 SELECT l.* INTO lease_row FROM sbam.customer_session_leases l
  WHERE l.tenant_id=p_tenant AND l.actor_id=p_actor AND l.id=p_lease
   AND l.deleted_at IS NULL FOR UPDATE;
 checked_clock:=clock_timestamp();
 IF checked_clock<identity_receipt.checked_at OR checked_clock>=identity_receipt.valid_until
  OR checked_clock>=p_source_until THEN
  RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
 END IF;
 mutation_clock:=checked_clock;
 fp:=encode(sha256(convert_to(jsonb_build_array(p_tenant,p_actor,p_project,p_lease,p_client,
  p_issuer,p_principal,p_family,p_subject,p_sid,p_principal_epoch,p_family_generation,
  p_binding_revision,p_grant_epoch,p_deployment,p_recovery_generation,p_required_role,
  ARRAY(SELECT DISTINCT x FROM unnest(p_verified_roles) x ORDER BY x))::text,'UTF8')),'hex');
 SELECT o.* INTO prior FROM sbam.customer_session_operations o
  WHERE o.tenant_id=p_tenant AND o.actor_id=p_actor AND o.operation_id=p_operation::text;
 IF FOUND THEN
  IF prior.fingerprint IS DISTINCT FROM fp OR prior.context_key IS DISTINCT FROM context_name THEN
   RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
  END IF;
  checked_clock:=clock_timestamp();
  IF checked_clock<mutation_clock OR checked_clock>=identity_receipt.valid_until
   OR checked_clock>=p_source_until THEN
   RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
  END IF;
  -- A historical receipt is never a new ALLOW, and cannot touch activity or caps.
  RETURN QUERY SELECT 'replay'::text,prior.result_reason::text,prior.result_revision,
   prior.result_expires_at,identity_receipt.backend_pid,identity_receipt.transaction_id,
   LEAST(identity_receipt.valid_until,p_source_until);
  RETURN;
 END IF;
 deny:=NULL; revision:=NULL; effective_expiry:=NULL;
 IF admission_row.id IS NULL OR lease_row.id IS NULL THEN
  deny:='unknown_session';
 ELSE
  IF checked_clock<lease_row.observed_at OR checked_clock<lease_row.last_interactive_at
   OR checked_clock<lease_row.initial_auth_at THEN
   RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
  END IF;
  cap_idle:=LEAST(cap_idle,lease_row.idle_seconds);
  cap_absolute:=LEAST(cap_absolute,lease_row.absolute_seconds);
  cap_token:=LEAST(cap_token,lease_row.token_seconds);
  cap_step:=LEAST(cap_step,lease_row.step_up_seconds);
  original_expiry:=LEAST(lease_row.initial_auth_at+make_interval(secs=>cap_absolute),
   lease_row.last_interactive_at+make_interval(secs=>cap_idle));
  effective_expiry:=original_expiry;
  IF admission_row.principal_id IS DISTINCT FROM p_principal

  OR admission_row.issuer_id IS DISTINCT FROM p_issuer
  OR admission_row.family_id IS DISTINCT FROM p_family
   OR admission_row.principal_security_epoch IS DISTINCT FROM p_principal_epoch
   OR admission_row.family_generation IS DISTINCT FROM p_family_generation
   OR admission_row.tenant_binding_revision IS DISTINCT FROM p_binding_revision
   OR lease_row.admission_id IS DISTINCT FROM admission_row.id

  OR lease_row.project_id IS DISTINCT FROM p_project
  OR lease_row.context_key IS DISTINCT FROM context_name

  OR lease_row.client_id IS DISTINCT FROM p_client
  OR lease_row.grant_epoch IS DISTINCT FROM p_grant_epoch THEN
   deny:='binding_changed';
  ELSIF admission_row.revoked THEN deny:='admission_revoked';
  ELSIF lease_row.revoked THEN deny:=lease_row.terminal_reason;
  ELSIF admission_row.auth_generation IS DISTINCT FROM lease_row.auth_generation THEN
   deny:='generation_superseded';
  ELSIF lease_row.deployment_id IS DISTINCT FROM p_deployment

  OR lease_row.recovery_generation IS DISTINCT FROM p_recovery_generation THEN
   deny:='recovery_changed';
  ELSIF checked_clock>=lease_row.initial_auth_at+make_interval(secs=>cap_absolute) THEN
   deny:='absolute_expired';
  ELSIF checked_clock>=lease_row.last_interactive_at+make_interval(secs=>cap_idle) THEN
   deny:='idle_expired';
  END IF;
  IF p_retain_until<GREATEST(checked_clock,
   lease_row.initial_auth_at+make_interval(secs=>lease_row.absolute_seconds)) THEN
   RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
  END IF;
  -- Reads NEVER update last_interactive_at, initial_auth_at or generation.
  UPDATE sbam.customer_session_leases SET observed_at=checked_clock,
   idle_seconds=cap_idle,absolute_seconds=cap_absolute,token_seconds=cap_token,
   step_up_seconds=cap_step,revoked=(deny IS NOT NULL),terminal_reason=deny,
   row_version=row_version+1,updated_at=checked_clock
   WHERE id=p_lease AND tenant_id=p_tenant AND actor_id=p_actor;
  revision:=lease_row.row_version+1;
 END IF;
 IF p_retain_until<checked_clock THEN
  RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
 END IF;
 INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,
  before,after,correlation_id,idempotency_key,at)
 VALUES(p_audit,p_tenant,p_actor::text,'customer_session_read','customer_session_lease',
  p_lease::text,NULL,jsonb_build_object('outcome',CASE WHEN deny IS NULL THEN
   'allow' ELSE 'deny' END,
  'reason',COALESCE(deny,'allowed')),p_operation::text,p_operation::text,checked_clock);
 INSERT INTO sbam.customer_session_operations(id,tenant_id,actor_id,operation_id,fingerprint,
  context_key,result_outcome,result_reason,result_revision,result_expires_at,
  result_idle_seconds,result_absolute_seconds,result_token_seconds,result_step_up_seconds,
  deny_until,row_version,created_at,updated_at,deleted_at)
 VALUES(p_operation,p_tenant,p_actor,p_operation::text,fp,context_name,
  CASE WHEN deny IS NULL THEN 'allow' ELSE 'deny' END,COALESCE(deny,'allowed'),revision,
  effective_expiry,CASE WHEN revision IS NULL THEN NULL ELSE cap_idle END,
  CASE WHEN revision IS NULL THEN NULL ELSE cap_absolute END,
  CASE WHEN revision IS NULL THEN NULL ELSE cap_token END,
  CASE WHEN revision IS NULL THEN
   NULL ELSE cap_step END,p_retain_until,1,checked_clock,checked_clock,NULL);
 checked_clock:=clock_timestamp();
 IF checked_clock<mutation_clock OR checked_clock>=identity_receipt.valid_until
  OR checked_clock>=p_source_until OR (deny IS NULL AND checked_clock>=effective_expiry) THEN
  RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
 END IF;
 RETURN QUERY SELECT CASE WHEN deny IS NULL THEN 'allow' ELSE 'deny' END,
  COALESCE(deny,'allowed'),revision,effective_expiry,identity_receipt.backend_pid,
  identity_receipt.transaction_id,LEAST(identity_receipt.valid_until,p_source_until);
EXCEPTION WHEN unique_violation OR check_violation OR foreign_key_violation
 OR numeric_value_out_of_range OR no_data_found OR too_many_rows THEN
 RAISE EXCEPTION 'customer session authority unavailable' USING ERRCODE='28000';
END $$;
ALTER FUNCTION bam_auth.admit_session_v1(
 uuid,bigint,text,oid,text,uuid,uuid,uuid,text,text,text,bigint,bigint,timestamptz,
 uuid,uuid,uuid,text,bigint,bigint,text,bigint,text,text[],uuid,uuid,timestamptz,timestamptz,integer)
 OWNER TO bam_auth_owner;
REVOKE ALL ON FUNCTION bam_auth.admit_session_v1(
 uuid,bigint,text,oid,text,uuid,uuid,uuid,text,text,text,bigint,bigint,timestamptz,
 uuid,uuid,uuid,text,bigint,bigint,text,bigint,text,text[],uuid,uuid,timestamptz,timestamptz,integer)
 FROM PUBLIC;
"""


def admission_ddl() -> tuple[str, ...]:
    """Owner-only exact column prerequisites, no caller roles or install side effects."""
    return (
        *(
            f"GRANT SELECT,UPDATE(row_version) ON sbam.{table} TO bam_auth_owner"
            for table in (
                "tenants",
                "projects",
                "users",
                "tenant_principal_bindings",
                "customer_security_epochs",
                "project_members",
                "customer_session_admissions",
            )
        ),
        "GRANT SELECT,UPDATE(observed_at,idle_seconds,absolute_seconds,token_seconds,"
        "step_up_seconds,revoked,terminal_reason,row_version,updated_at) ON "
        "sbam.customer_session_leases TO bam_auth_owner",
        "GRANT SELECT,INSERT ON sbam.customer_session_operations TO bam_auth_owner",
        "GRANT INSERT ON sbam.audit_log TO bam_auth_owner",
        ADMISSION_SQL,
    )
