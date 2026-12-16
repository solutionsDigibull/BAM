# RED DDL PROPOSAL (nothing built): system-start grants (A7) + recovery-generation binding for job grants — builder 10e850, 2026-12-13

Supersedes the sketch in `job-system-grant-proposal.md`. Baseline head 0114 (lineage). Proposed migration **0115_job_grant_recovery_system_scopes** (central owner to confirm the number).
Model = the human path: `apply_lease_mutation_v1` receives `p_recovery bigint, p_deployment text` from the PYTHON recovery permit (`identity/joined_runtime.py::RecoveryPermit`, owner-only file published outside SQL, <=30 s) and compares them to the lease row under the lock (RF1-RF4). The DB never mints its own permit.

## 1. Schema (migration 0115)
```sql
ALTER TABLE sbam.job_run_grants ADD COLUMN recovery_generation bigint, ADD COLUMN deployment_id text;   -- NULL = minted before 0115 => capture refuses (fail closed)
ALTER TABLE sbam.job_run_grants ADD CONSTRAINT ck_job_run_grants_recovery_pair
  CHECK ((recovery_generation IS NULL) = (deployment_id IS NULL) AND (recovery_generation IS NULL OR recovery_generation >= 0));
CREATE TABLE sbam.job_system_scopes (            -- platform catalog, owner-SELECT only, migration-seeded (like job_spawn_policy)
  scope VARCHAR(48) PRIMARY KEY CHECK (scope ~ '^[a-z][a-z_]{0,47}$'),
  max_seconds INTEGER NOT NULL CHECK (max_seconds BETWEEN 60 AND 86400),
  project_required BOOLEAN NOT NULL);
INSERT INTO sbam.job_system_scopes VALUES ('ingest_version',21600,true),('start_waiting',3600,false),('derived_sweep',3600,false),('purge_deleted',3600,false);
```
User-attributed scopes (`pipeline`, `export`, `masters_scan`, `sub_skill_build`) are NOT in this table: a system caller can never mint authority for them. Registered in policy catalog (`_PC`) and `_NO_WRITE`.

## 2. New routine `bam_auth.mint_system_job_grant_v1`
```sql
CREATE FUNCTION bam_auth.mint_system_job_grant_v1(p_scope text, p_project uuid, p_workflow text, p_run text,
  p_max_seconds integer, p_recovery bigint, p_deployment text, p_permit_until timestamptz)
RETURNS uuid LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; sc sbam.job_system_scopes%ROWTYPE; ten record; prj record; nowts timestamptz; gid uuid; ex sbam.job_run_grants%ROWTYPE; aud uuid;
BEGIN
 t := bam_auth.caller_tenant_v1();
 IF p_scope IS NULL OR p_workflow IS NULL OR length(p_workflow) NOT BETWEEN 1 AND 200 OR p_run IS NULL OR length(p_run) NOT BETWEEN 1 AND 64
  OR p_max_seconds IS NULL OR p_recovery IS NULL OR p_recovery < 0 OR p_deployment IS NULL OR length(p_deployment) NOT BETWEEN 1 AND 100
  OR p_permit_until IS NULL THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;
 nowts := clock_timestamp();
 IF p_permit_until <= nowts OR p_permit_until > nowts + interval '30 seconds' THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;  -- RF3/RF4
 SELECT s.* INTO sc FROM sbam.job_system_scopes s WHERE s.scope=p_scope;
 IF NOT FOUND OR p_max_seconds > sc.max_seconds OR p_max_seconds < 60 OR (sc.project_required <> (p_project IS NOT NULL)) THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;
 SELECT x.status INTO ten FROM sbam.tenants x WHERE x.id=t FOR SHARE;                       -- R2
 IF NOT FOUND OR ten.status IS DISTINCT FROM 'ACTIVE' THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;
 IF p_project IS NOT NULL THEN                                                              -- R3
  SELECT p.status,p.deleted_at INTO prj FROM sbam.projects p WHERE p.tenant_id=t AND p.id=p_project FOR SHARE;
  IF NOT FOUND OR prj.status IS DISTINCT FROM 'ACTIVE' OR prj.deleted_at IS NOT NULL THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;
 END IF;
 INSERT INTO sbam.job_run_grants(id,tenant_id,project_id,temporal_workflow_id,temporal_run_id,authority_class,origin_user_id,origin_admission_id,
   started_at,lease_until,max_until,revision,recovery_generation,deployment_id,created_by,row_version)
  VALUES(gen_random_uuid(),t,p_project,p_workflow,p_run,'TENANT_DURABLE',NULL,NULL,nowts,nowts+make_interval(secs=>LEAST(p_max_seconds,3600)),
   nowts+make_interval(secs=>p_max_seconds),1,p_recovery,p_deployment,'system:'||p_scope,1)
  ON CONFLICT (tenant_id,temporal_workflow_id,temporal_run_id) DO NOTHING RETURNING id INTO gid;
 IF gid IS NULL THEN                                   -- idempotent; a DIFFERENT class/project/scope/generation is refused (no re-mint of a revoked user-attributed run)
  SELECT j.* INTO ex FROM sbam.job_run_grants j WHERE j.tenant_id=t AND j.temporal_workflow_id=p_workflow AND j.temporal_run_id=p_run;
  IF ex.authority_class<>'TENANT_DURABLE' OR ex.project_id IS DISTINCT FROM p_project OR ex.revoked_at IS NOT NULL
   OR ex.recovery_generation IS DISTINCT FROM p_recovery OR ex.deployment_id IS DISTINCT FROM p_deployment
   OR NOT EXISTS (SELECT 1 FROM sbam.job_run_lineage l WHERE l.tenant_id=t AND l.grant_id=ex.id AND l.workflow_id=p_workflow AND l.run_id=p_run AND l.operation_scope=p_scope AND l.parent_workflow_id IS NULL)
  THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;
  RETURN ex.id;
 END IF;
 INSERT INTO sbam.job_run_lineage(id,tenant_id,grant_id,workflow_id,run_id,operation_scope,state,created_by,row_version)
  VALUES(gen_random_uuid(),t,gid,p_workflow,p_run,p_scope,'BOUND','system:'||p_scope,1);
 aud := gen_random_uuid();                              -- ONE audit row, ids only
 INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at)
  VALUES(aud,t,'system:'||p_scope,'JOB_SYSTEM_GRANT_MINTED','job_run_grant',gid::text,
   jsonb_build_object('scope',p_scope,'project_id',p_project,'max_seconds',p_max_seconds),'system-start',nowts);
 RETURN gid;
END $$;
```
Grants: `OWNER bam_auth_owner`, `REVOKE ALL FROM PUBLIC`, `EXECUTE` to the **JOB** group only (never COMMAND/READ/PRIVATE); owner gets `SELECT` on `job_system_scopes` and `INSERT` on `audit_log` (already held). The caller still must have read the committed fact that justifies the start (an UPLOADED version, a due purge) on its own JOB session before calling; the routine bounds WHAT may start (scope table), WHERE (tenant fence, project ACTIVE) and HOW LONG (<=max, first lease <=3600), not WHY.

## 3. Changes to existing routines (recovery generation)
* `create_job_run_grant_v1(uuid,text,text,text,uuid,uuid,integer)` -> `(...,integer,bigint,text,timestamptz)`: stamps `recovery_generation, deployment_id` from the permit the human command already holds; same permit-window check (<=30 s). COMMAND callers (`core/job_grants.py`) pass the permit of the running `JoinedCommandRuntime`.
* `job_run_capture_v1(text,text)` -> `(text,text,bigint,text,timestamptz)`: after locking and re-reading the grant (the existing `FOR SHARE`), add
  `IF g.recovery_generation IS NULL OR g.recovery_generation <> p_recovery OR g.deployment_id IS DISTINCT FROM p_deployment OR p_permit_until <= clock_timestamp() OR p_permit_until > clock_timestamp()+interval '30 seconds' THEN refuse`.
  Descendants resolve to the root grant first (`job_root_v1`), so the whole tree is fenced by the ROOT's stamp. `register_job_child_intent_v1` / `bind_job_child_run_v1` pass the same arguments through to the internal capture call.
* `apply_job_operation_v1` is unchanged (it runs after a successful capture in the same transaction).
* Python: `run_job_activity` / `register_child_intent` / `bind_child_run` take the permit from the job runtime (the worker needs the owner-only permit file, same as the API: `RECOVERY_LEASE_PATH`) — **deployment prerequisite**: every worker process gets the permit file; a missing/stale permit refuses (RF1).
* After a restore/break-glass bumps the generation (RF2/RF6), every earlier grant (and so every descendant) is refused at its next activity; NULL (pre-0115) grants are refused too. Pre-existing runs must be drained before 0115 (grants live <=24 h).

## 4. Tests (PG, per patterns §9)
positive (system mint: one grant + one root lineage + one audit; replay returns the same grant); negative (unknown scope / over max / project-required mismatch / suspended tenant / archived project / user-attributed scope name / expired or far-future permit / existing differing class, project, scope or generation / revoked existing => 0 rows);
cross-tenant (tenant B JOB login cannot mint or capture A); privilege (EXECUTE JOB-only; COMMAND/READ/PRIVATE/PUBLIC denied; owner has no UPDATE on `recovery_generation`);
recovery (stale generation => capture refused; changed deployment => refused; NULL-stamped legacy grant => refused; descendant of a stale root => refused; generation bump after mint => in-flight activity refused at the next call, no business write);
concurrency (parallel identical mints => one grant, one audit).

## 5. Open points for you
a. Confirm the permit parameters on the routines (vs reading a session GUC set by the runtime): I follow `apply_lease_mutation_v1`, which takes them as arguments.
b. Seed list for `job_system_scopes` (ingest_version, start_waiting, derived_sweep, purge_deleted) and their `max_seconds`.
c. Migration number 0115 and whether grants created by the system path should require the same `p_permit_until` window (proposed yes).
