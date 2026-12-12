# ruff: noqa: E501, S608
"""Reviewed JOB authority routines (docs/security/job-authority.md). Frozen DDL, never installed on import.

A durable job is authorized by its RUN GRANT (`sbam.job_run_grants`), not by a human session. Every
routine is SECURITY DEFINER, owner `bam_auth_owner`, fixed `search_path`, PUBLIC revoked, and derives the
tenant from the caller's own fixed LOGIN (`bam_auth.caller_tenant_v1`): nothing takes a tenant argument.

JOB group (tenant JOB logins) gets EXACTLY:
  assert_job_credential_v1  the C0 proof bound to 'job' (the COMMAND/PRIVATE routines stay bound to theirs)
  job_run_capture_v1        takes tenant, project and the run grant FOR SHARE and HOLDS them to COMMIT
  apply_job_operation_v1    claims the (run, activity) journal slot; a committed slot is a REPLAY
  renew_job_run_v1          bounded lease renewal (the only routine that takes the grant FOR UPDATE for a job)
COMMAND group (the human start / cancel paths) gets EXACTLY:
  create_job_run_grant_v1, revoke_job_run_v1, revoke_project_job_runs_v1

LOCK ORDER (identical in every routine): [principal, family when SESSION_BOUND] -> tenant -> project ->
run grant -> origin user -> origin binding -> origin membership. Capture takes SHARE only, so concurrent
activities of one run never serialize. A revocation either WAITS for the in-flight activity's commit or
wins and the activity is refused. Tenant suspend, project archive, user disable, binding retire and
membership removal are plain row UPDATE/DELETE writers: their row locks already conflict with the SHARE
locks held here, so they need no change; only an explicit cancel takes the grant FOR UPDATE.
"""

from sbam_api.db.auth_command_sql import CREDENTIAL_SQL

OWNER = "bam_auth_owner"
JOB_CREDENTIAL_SIGNATURE = "bam_auth.assert_job_credential_v1(uuid,bigint,text,oid,text)"
CAPTURE_SIGNATURE = "bam_auth.job_run_capture_v1(text,text)"
OPERATION_SIGNATURE = "bam_auth.apply_job_operation_v1(text,text,text,text,text,text)"
RENEW_SIGNATURE = "bam_auth.renew_job_run_v1(text,text,integer)"
CREATE_SIGNATURE = "bam_auth.create_job_run_grant_v1(uuid,text,text,text,uuid,uuid,integer)"
REVOKE_SIGNATURE = "bam_auth.revoke_job_run_v1(uuid,text,text,text)"
REVOKE_PROJECT_SIGNATURE = "bam_auth.revoke_project_job_runs_v1(uuid,text)"

JOB_SIGNATURES = (
    JOB_CREDENTIAL_SIGNATURE,
    CAPTURE_SIGNATURE,
    OPERATION_SIGNATURE,
    RENEW_SIGNATURE,
)
COMMAND_SIGNATURES = (CREATE_SIGNATURE, REVOKE_SIGNATURE, REVOKE_PROJECT_SIGNATURE)

# The C0 proof: the identical body, bound to 'job'.
JOB_CREDENTIAL_SQL = CREDENTIAL_SQL.replace(
    "assert_credential_v1", "assert_job_credential_v1"
).replace("'command'::text", "'job'::text")

_REFUSE = "RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'"

ROUTINES_SQL = rf"""
CREATE FUNCTION bam_auth.job_run_capture_v1(p_workflow text, p_run text)
RETURNS TABLE(grant_id uuid, project_id uuid, authority_class text, origin_user_id uuid,
 revision integer, lease_until timestamptz)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; pid uuid; cls text; ouser uuid; oadm uuid; ten record; prj record; g sbam.job_run_grants%ROWTYPE;
 usr record; adm sbam.customer_session_admissions%ROWTYPE; princ sbam.global_principals%ROWTYPE;
 fam sbam.global_session_families%ROWTYPE; lse sbam.customer_session_leases%ROWTYPE;
BEGIN
 t := bam_auth.caller_tenant_v1();
 IF p_workflow IS NULL OR length(p_workflow) NOT BETWEEN 1 AND 200
  OR p_run IS NULL OR length(p_run) NOT BETWEEN 1 AND 64 THEN {_REFUSE}; END IF;
 -- the immutable identity of the run (project, class, origin) is read unlocked; everything that can
 -- CHANGE the decision is then locked in the fixed order below and re-read under the lock
 SELECT j.project_id,j.authority_class,j.origin_user_id,j.origin_admission_id INTO pid,cls,ouser,oadm
  FROM sbam.job_run_grants j WHERE j.tenant_id=t AND j.temporal_workflow_id=p_workflow
   AND j.temporal_run_id=p_run AND j.deleted_at IS NULL;
 IF NOT FOUND THEN {_REFUSE}; END IF;
 IF cls='SESSION_BOUND' THEN  -- same R0/R1 order as the human path: principal, then family
  SELECT a.* INTO adm FROM sbam.customer_session_admissions a
   WHERE a.tenant_id=t AND a.id=oadm AND a.actor_id=ouser AND a.deleted_at IS NULL;
  IF NOT FOUND OR adm.revoked THEN {_REFUSE}; END IF;
  SELECT g2.* INTO princ FROM sbam.global_principals g2 WHERE g2.principal_id=adm.principal_id FOR SHARE;
  IF NOT FOUND OR princ.account_state<>'ACTIVE' OR princ.principal_security_epoch<>adm.principal_security_epoch THEN {_REFUSE}; END IF;
  SELECT f.* INTO fam FROM sbam.global_session_families f WHERE f.family_id=adm.family_id FOR SHARE;
  IF NOT FOUND OR fam.state<>'ACTIVE' OR fam.family_generation<>adm.family_generation THEN {_REFUSE}; END IF;
 END IF;
 SELECT x.status INTO ten FROM sbam.tenants x WHERE x.id=t FOR SHARE;
 IF NOT FOUND OR ten.status IS DISTINCT FROM 'ACTIVE' THEN {_REFUSE}; END IF;
 IF pid IS NOT NULL THEN  -- a tenant-scope run (NULL project) has no project to lock
  SELECT p.status,p.deleted_at INTO prj FROM sbam.projects p WHERE p.tenant_id=t AND p.id=pid FOR SHARE;
  IF NOT FOUND OR prj.status IS DISTINCT FROM 'ACTIVE' OR prj.deleted_at IS NOT NULL THEN {_REFUSE}; END IF;
 END IF;
 SELECT j.* INTO g FROM sbam.job_run_grants j WHERE j.tenant_id=t AND j.temporal_workflow_id=p_workflow
   AND j.temporal_run_id=p_run AND j.deleted_at IS NULL FOR SHARE;
 IF NOT FOUND OR g.revoked_at IS NOT NULL OR clock_timestamp()>=g.lease_until THEN {_REFUSE}; END IF;
 IF g.project_id IS DISTINCT FROM pid OR g.authority_class IS DISTINCT FROM cls
  OR g.origin_user_id IS DISTINCT FROM ouser OR g.origin_admission_id IS DISTINCT FROM oadm THEN {_REFUSE}; END IF;
 IF cls<>'TENANT_DURABLE' THEN  -- the ORIGIN user's authority over this project must still stand
  SELECT u.status,u.deleted_at,u.portal_roles INTO usr FROM sbam.users u
   WHERE u.tenant_id=t AND u.id=ouser FOR SHARE;
  IF NOT FOUND OR usr.status IS DISTINCT FROM 'ACTIVE' OR usr.deleted_at IS NOT NULL THEN {_REFUSE}; END IF;
  PERFORM 1 FROM sbam.tenant_principal_bindings b WHERE b.tenant_id=t AND b.user_id=ouser
   AND b.binding_state='ACTIVE' FOR SHARE;
  IF NOT FOUND THEN {_REFUSE}; END IF;
  IF NOT ('sbam-admin'=ANY(usr.portal_roles)) THEN
   IF pid IS NULL THEN {_REFUSE}; END IF;  -- tenant scope needs a tenant admin, never a project member
   PERFORM 1 FROM sbam.project_members m WHERE m.tenant_id=t AND m.project_id=pid AND m.user_id=ouser
    AND m.deleted_at IS NULL FOR SHARE;
   IF NOT FOUND THEN {_REFUSE}; END IF;
  END IF;
 END IF;
 IF cls='SESSION_BOUND' THEN  -- the live lease of that very session must also stand
  SELECT l.* INTO lse FROM sbam.customer_session_leases l
   WHERE l.tenant_id=t AND l.admission_id=adm.id AND l.context_key='tenant' AND l.deleted_at IS NULL FOR SHARE;
  IF NOT FOUND OR lse.revoked OR clock_timestamp()>=LEAST(lse.initial_auth_at+make_interval(secs=>lse.absolute_seconds),
    lse.last_interactive_at+make_interval(secs=>lse.idle_seconds)) THEN {_REFUSE}; END IF;
 END IF;
 RETURN QUERY SELECT g.id,g.project_id,g.authority_class::text,g.origin_user_id,g.revision,g.lease_until;
END $$;

CREATE FUNCTION bam_auth.apply_job_operation_v1(
 p_workflow text, p_run text, p_activity text, p_fingerprint text, p_outcome text, p_reason text)
RETURNS text LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; g sbam.job_run_grants%ROWTYPE; n integer; prior sbam.job_operations%ROWTYPE;
BEGIN
 t := bam_auth.caller_tenant_v1();
 IF p_workflow IS NULL OR p_run IS NULL OR p_activity IS NULL OR length(p_activity) NOT BETWEEN 1 AND 200
  OR p_fingerprint IS NULL OR p_fingerprint !~ '^[0-9a-f]{{64}}$'
  OR p_outcome NOT IN ('allow','deny') OR p_reason IS NULL OR length(p_reason) NOT BETWEEN 1 AND 64 THEN {_REFUSE}; END IF;
 -- the journal can only be written under a live grant (capture held it FOR SHARE in this transaction)
 SELECT j.* INTO g FROM sbam.job_run_grants j WHERE j.tenant_id=t AND j.temporal_workflow_id=p_workflow
   AND j.temporal_run_id=p_run AND j.deleted_at IS NULL FOR SHARE;
 IF NOT FOUND OR g.revoked_at IS NOT NULL OR clock_timestamp()>=g.lease_until THEN {_REFUSE}; END IF;
 INSERT INTO sbam.job_operations(id,tenant_id,grant_id,activity_id,fingerprint,outcome,reason,created_by,row_version)
  VALUES(gen_random_uuid(),t,g.id,p_activity,p_fingerprint,p_outcome,p_reason,'job',1)
  ON CONFLICT (tenant_id,grant_id,activity_id) DO NOTHING;
 GET DIAGNOSTICS n = ROW_COUNT;
 IF n=1 THEN RETURN 'recorded'; END IF;
 SELECT o.* INTO prior FROM sbam.job_operations o WHERE o.tenant_id=t AND o.grant_id=g.id AND o.activity_id=p_activity;
 IF prior.fingerprint=p_fingerprint THEN RETURN 'replay'; END IF;
 RETURN 'conflict';  -- the same activity id with a different command/payload is never a replay
END $$;

CREATE FUNCTION bam_auth.renew_job_run_v1(p_workflow text, p_run text, p_extend_seconds integer)
RETURNS timestamptz LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; pid uuid; ten record; prj record; g sbam.job_run_grants%ROWTYPE; nxt timestamptz;
BEGIN
 t := bam_auth.caller_tenant_v1();
 IF p_workflow IS NULL OR p_run IS NULL OR p_extend_seconds IS NULL OR p_extend_seconds NOT BETWEEN 1 AND 1800 THEN {_REFUSE}; END IF;
 SELECT j.project_id INTO pid FROM sbam.job_run_grants j WHERE j.tenant_id=t AND j.temporal_workflow_id=p_workflow
   AND j.temporal_run_id=p_run AND j.deleted_at IS NULL;
 IF NOT FOUND THEN {_REFUSE}; END IF;
 SELECT x.status INTO ten FROM sbam.tenants x WHERE x.id=t FOR SHARE;
 IF NOT FOUND OR ten.status IS DISTINCT FROM 'ACTIVE' THEN {_REFUSE}; END IF;
 IF pid IS NOT NULL THEN
  SELECT p.status,p.deleted_at INTO prj FROM sbam.projects p WHERE p.tenant_id=t AND p.id=pid FOR SHARE;
  IF NOT FOUND OR prj.status IS DISTINCT FROM 'ACTIVE' OR prj.deleted_at IS NOT NULL THEN {_REFUSE}; END IF;
 END IF;
 SELECT j.* INTO g FROM sbam.job_run_grants j WHERE j.tenant_id=t AND j.temporal_workflow_id=p_workflow
   AND j.temporal_run_id=p_run AND j.deleted_at IS NULL FOR UPDATE;
 IF NOT FOUND OR g.revoked_at IS NOT NULL OR clock_timestamp()>=g.lease_until THEN {_REFUSE}; END IF;
 nxt := LEAST(g.lease_until+make_interval(secs=>p_extend_seconds), g.max_until);
 IF nxt>g.lease_until THEN
  UPDATE sbam.job_run_grants SET lease_until=nxt,revision=revision+1,row_version=row_version+1,updated_at=clock_timestamp()
   WHERE id=g.id;
 END IF;
 RETURN nxt;
END $$;

CREATE FUNCTION bam_auth.create_job_run_grant_v1(
 p_project uuid, p_workflow text, p_run text, p_class text, p_origin_user uuid, p_origin_admission uuid,
 p_max_seconds integer)
RETURNS uuid LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; ten record; prj record; usr record; adm sbam.customer_session_admissions%ROWTYPE; nowts timestamptz;
 gid uuid; existing sbam.job_run_grants%ROWTYPE; first_lease integer;
BEGIN
 t := bam_auth.caller_tenant_v1();
 IF p_workflow IS NULL OR length(p_workflow) NOT BETWEEN 1 AND 200
  OR p_run IS NULL OR length(p_run) NOT BETWEEN 1 AND 64
  OR p_class NOT IN ('TENANT_DURABLE','USER_ATTRIBUTED','SESSION_BOUND')
  OR (p_project IS NULL AND p_class NOT IN ('TENANT_DURABLE','USER_ATTRIBUTED'))  -- tenant scope: never SESSION_BOUND
  OR p_max_seconds IS NULL OR p_max_seconds NOT BETWEEN 60 AND 604800
  OR (p_class='TENANT_DURABLE' AND (p_origin_user IS NOT NULL OR p_origin_admission IS NOT NULL))
  OR (p_class='USER_ATTRIBUTED' AND (p_origin_user IS NULL OR p_origin_admission IS NOT NULL))
  OR (p_class='SESSION_BOUND' AND (p_origin_user IS NULL OR p_origin_admission IS NULL)) THEN {_REFUSE}; END IF;
 SELECT x.status INTO ten FROM sbam.tenants x WHERE x.id=t FOR SHARE;
 IF NOT FOUND OR ten.status IS DISTINCT FROM 'ACTIVE' THEN {_REFUSE}; END IF;
 IF p_project IS NOT NULL THEN
  SELECT p.status,p.deleted_at INTO prj FROM sbam.projects p WHERE p.tenant_id=t AND p.id=p_project FOR SHARE;
  IF NOT FOUND OR prj.status IS DISTINCT FROM 'ACTIVE' OR prj.deleted_at IS NOT NULL THEN {_REFUSE}; END IF;
 END IF;
 IF p_class<>'TENANT_DURABLE' THEN
  SELECT u.status,u.deleted_at,u.portal_roles INTO usr FROM sbam.users u WHERE u.tenant_id=t AND u.id=p_origin_user FOR SHARE;
  IF NOT FOUND OR usr.status IS DISTINCT FROM 'ACTIVE' OR usr.deleted_at IS NOT NULL THEN {_REFUSE}; END IF;
  IF p_project IS NULL AND NOT ('sbam-admin'=ANY(usr.portal_roles)) THEN {_REFUSE}; END IF;  -- tenant scope: a tenant admin
 END IF;
 IF p_class='SESSION_BOUND' THEN
  SELECT a.* INTO adm FROM sbam.customer_session_admissions a
   WHERE a.tenant_id=t AND a.id=p_origin_admission AND a.actor_id=p_origin_user AND a.deleted_at IS NULL FOR SHARE;
  IF NOT FOUND OR adm.revoked THEN {_REFUSE}; END IF;
 END IF;
 nowts := clock_timestamp();
 first_lease := LEAST(p_max_seconds,3600);
 INSERT INTO sbam.job_run_grants(id,tenant_id,project_id,temporal_workflow_id,temporal_run_id,authority_class,
   origin_user_id,origin_admission_id,started_at,lease_until,max_until,revision,created_by,row_version)
  VALUES(gen_random_uuid(),t,p_project,p_workflow,p_run,p_class,p_origin_user,p_origin_admission,nowts,
   nowts+make_interval(secs=>first_lease),nowts+make_interval(secs=>p_max_seconds),1,'job-start',1)
  ON CONFLICT (tenant_id,temporal_workflow_id,temporal_run_id) DO NOTHING RETURNING id INTO gid;
 IF gid IS NOT NULL THEN RETURN gid; END IF;
 SELECT j.* INTO existing FROM sbam.job_run_grants j WHERE j.tenant_id=t AND j.temporal_workflow_id=p_workflow AND j.temporal_run_id=p_run;
 IF existing.project_id IS DISTINCT FROM p_project OR existing.authority_class IS DISTINCT FROM p_class
  OR existing.origin_user_id IS DISTINCT FROM p_origin_user
  OR existing.origin_admission_id IS DISTINCT FROM p_origin_admission THEN {_REFUSE}; END IF;
 RETURN existing.id;  -- idempotent: the same start twice is the same grant
END $$;

CREATE FUNCTION bam_auth.revoke_job_run_v1(p_project uuid, p_workflow text, p_run text, p_reason text)
RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; ten record; prj record; g sbam.job_run_grants%ROWTYPE;
BEGIN
 t := bam_auth.caller_tenant_v1();
 IF p_workflow IS NULL OR p_run IS NULL
  OR p_reason NOT IN ('cancelled','tenant_suspended','project_archived','origin_user_disabled','session_revoked','lease_expired','erased') THEN {_REFUSE}; END IF;
 SELECT x.status INTO ten FROM sbam.tenants x WHERE x.id=t FOR SHARE;
 IF NOT FOUND THEN {_REFUSE}; END IF;
 IF p_project IS NOT NULL THEN
  SELECT p.status INTO prj FROM sbam.projects p WHERE p.tenant_id=t AND p.id=p_project FOR SHARE;
  IF NOT FOUND THEN {_REFUSE}; END IF;
 END IF;
 SELECT j.* INTO g FROM sbam.job_run_grants j WHERE j.tenant_id=t AND j.project_id IS NOT DISTINCT FROM p_project
   AND j.temporal_workflow_id=p_workflow AND j.temporal_run_id=p_run AND j.deleted_at IS NULL FOR UPDATE;
 IF NOT FOUND OR g.revoked_at IS NOT NULL THEN RETURN 0; END IF;
 UPDATE sbam.job_run_grants SET revoked_at=clock_timestamp(),revoke_reason=p_reason,revision=revision+1,
  row_version=row_version+1,updated_at=clock_timestamp() WHERE id=g.id;
 RETURN 1;
END $$;

CREATE FUNCTION bam_auth.revoke_project_job_runs_v1(p_project uuid, p_reason text)
RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; ten record; prj record; n integer;
BEGIN
 t := bam_auth.caller_tenant_v1();
 IF p_project IS NULL OR p_reason NOT IN ('cancelled','tenant_suspended','project_archived','erased') THEN {_REFUSE}; END IF;
 SELECT x.status INTO ten FROM sbam.tenants x WHERE x.id=t FOR SHARE;
 IF NOT FOUND THEN {_REFUSE}; END IF;
 SELECT p.status INTO prj FROM sbam.projects p WHERE p.tenant_id=t AND p.id=p_project FOR SHARE;
 IF NOT FOUND THEN {_REFUSE}; END IF;
 -- one statement, rows locked in id order, so two revokers never take them crosswise
 WITH locked AS (
  SELECT j.id FROM sbam.job_run_grants j WHERE j.tenant_id=t AND j.project_id=p_project
   AND j.revoked_at IS NULL AND j.deleted_at IS NULL ORDER BY j.id FOR UPDATE)
 UPDATE sbam.job_run_grants g SET revoked_at=clock_timestamp(),revoke_reason=p_reason,revision=g.revision+1,
  row_version=g.row_version+1,updated_at=clock_timestamp() FROM locked WHERE g.id=locked.id;
 GET DIAGNOSTICS n = ROW_COUNT;
 RETURN n;
END $$;
"""

_FUNCTIONS = (
    JOB_CREDENTIAL_SIGNATURE,
    CAPTURE_SIGNATURE,
    OPERATION_SIGNATURE,
    RENEW_SIGNATURE,
    *COMMAND_SIGNATURES,
)
OWNERSHIP = tuple(f"ALTER FUNCTION {s} OWNER TO {OWNER}" for s in _FUNCTIONS) + tuple(
    f"REVOKE ALL ON FUNCTION {s} FROM PUBLIC" for s in _FUNCTIONS
)
# What the definer owner needs beyond the central authority install (idempotent grants).
OWNER_GRANTS = (
    f"GRANT SELECT, INSERT, UPDATE ON sbam.job_run_grants, sbam.job_operations TO {OWNER}",
    # FOR SHARE needs a column UPDATE privilege; one audit column, the rows stay unchangeable
    f"GRANT SELECT (id,tenant_id,status,deleted_at), UPDATE (updated_at) ON sbam.projects TO {OWNER}",
    f"GRANT SELECT (id,status), UPDATE (updated_at) ON sbam.tenants TO {OWNER}",
    f"GRANT SELECT (tenant_id,project_id,user_id,deleted_at), UPDATE (updated_at) ON sbam.project_members TO {OWNER}",
    f"GRANT SELECT (portal_roles) ON sbam.users TO {OWNER}",
)


def job_ddl() -> tuple[str, ...]:
    """Maintenance recipe on top of an installed central authority; no caller EXECUTE grant here."""
    return (*OWNER_GRANTS, JOB_CREDENTIAL_SQL, ROUTINES_SQL, *OWNERSHIP)
