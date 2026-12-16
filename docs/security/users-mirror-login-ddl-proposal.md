# PROPOSAL (RED review needed, nothing built): `bam_auth.mirror_login_v1` — item B

Builder 10e850, 2026-12-13. Implements `users-mirror-login-contract.md` R1–R5. **No migration number is
requested and no code is built until RED signs this off.** A new SECURITY DEFINER routine + its EXECUTE grant
is RED (patterns §10).

## Shape (R5)
Schema `bam_auth`, owner `bam_auth_owner` (the existing central-authority owner), `SECURITY DEFINER`, fixed
`search_path=pg_catalog,pg_temp`, schema-qualified objects, no dynamic SQL, bounded typed arguments, PUBLIC
revoked, EXECUTE only to the tenant COMMAND runtime group (`bam_rt_command`, same `execute_grants(group)`
mechanism as `admit_session_v1`). The tenant is `bam_auth.caller_tenant_v1()` (derived from the authenticated
`session_user`) — **never an argument**. One audit row per outcome on the caller tenant. Idempotent.

```sql
CREATE FUNCTION bam_auth.mirror_login_v1(
  p_subject text, p_email text, p_display_name text, p_sid text, p_email_verified boolean)
RETURNS TABLE(status text, portal_roles text[], activated boolean, logged_in boolean,
              email_changed boolean, old_email text)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; nowts timestamptz; u sbam.users%ROWTYPE; eligible boolean := false;
        do_mail boolean; did_act boolean := false; did_login boolean := false; did_mail boolean := false;
        old_mail text;
BEGIN
 IF p_subject IS NULL OR length(p_subject) NOT BETWEEN 1 AND 64
  OR (p_email IS NOT NULL AND length(p_email) > 254)
  OR (p_display_name IS NOT NULL AND length(p_display_name) > 255)
  OR (p_sid IS NOT NULL AND length(p_sid) > 64) OR p_email_verified IS NULL THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 t := bam_auth.caller_tenant_v1(); nowts := clock_timestamp();
 -- R4: the routine NEVER inserts. No row => no row returned (the caller denies; row creation belongs to the
 -- provisioning/invitation joined commands).
 SELECT * INTO u FROM sbam.users WHERE tenant_id=t AND keycloak_sub=p_subject AND deleted_at IS NULL
  FOR NO KEY UPDATE;                                   -- the ONE row lock: parallel first requests queue here
 IF NOT FOUND THEN RETURN; END IF;
 IF u.status='DEACTIVATED' THEN                        -- no mirror, no activation, no roles
  status := u.status; portal_roles := '{}'; RETURN NEXT; RETURN;
 END IF;
 -- R3 (tightened, see Q1): metadata mirrors only from a VERIFIED mailbox; one conditional UPDATE per change.
 do_mail := p_email_verified AND p_email IS NOT NULL AND u.email IS DISTINCT FROM p_email;
 old_mail := u.email;
 IF do_mail OR u.display_name IS DISTINCT FROM p_display_name THEN
  UPDATE sbam.users SET email = CASE WHEN do_mail THEN p_email ELSE email END,
         display_name = p_display_name, updated_at=nowts, row_version=row_version+1
   WHERE id=u.id AND tenant_id=t AND (do_mail OR display_name IS DISTINCT FROM p_display_name);
  did_mail := do_mail;
 END IF;
 IF p_sid IS NOT NULL AND u.last_session_id IS DISTINCT FROM p_sid THEN
  UPDATE sbam.users SET last_session_id=p_sid, last_login_at=nowts, updated_at=nowts, row_version=row_version+1
   WHERE id=u.id AND tenant_id=t AND last_session_id IS DISTINCT FROM p_sid;
  did_login := FOUND;
 END IF;
 -- R1: activation = verified mailbox AND eligible state, in ONE conditional UPDATE (no TOCTOU).
 IF u.status='INVITED' THEN
  UPDATE sbam.users x SET status='ACTIVE', updated_at=nowts, row_version=x.row_version+1
   WHERE x.id=u.id AND x.tenant_id=t AND x.status='INVITED' AND x.deleted_at IS NULL
     AND p_email_verified AND p_email IS NOT NULL AND lower(x.email)=lower(p_email)   -- mailbox == the invited address
     AND ( EXISTS (SELECT 1 FROM sbam.invitations i
                    WHERE i.tenant_id=t AND lower(i.email)=lower(x.email) AND i.deleted_at IS NULL
                      AND (i.state='ACCEPTED' OR (i.state='PENDING' AND i.expires_at > nowts)))
        OR EXISTS (SELECT 1 FROM sbam.identity_provisioning_operations o
                    WHERE o.tenant_id=t AND o.source_kind='INVITATION' AND o.idp_subject=p_subject
                      AND o.checkpoint IN ('ACTIVE','COMPLETE') AND o.deleted_at IS NULL) );
  did_act := FOUND;
  IF did_act THEN
   INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at)
   VALUES(gen_random_uuid(),t,p_subject,'USER_ACTIVATED','user',u.id::text,
          jsonb_build_object('via','first_login','email_verified',true),'mirror-login',nowts);
  END IF;
 END IF;
 IF did_login THEN                                     -- one LOGIN per new session (the UPDATE that changed the row)
  INSERT INTO sbam.audit_log(...,'LOGIN',...,jsonb_build_object('first_login',false)...);
 END IF;
 IF did_mail THEN                                      -- old address stays in the trail
  INSERT INTO sbam.audit_log(...,'USER_EMAIL_CHANGED',...,jsonb_build_object('email',old_mail),jsonb_build_object('email',p_email)...);
 END IF;
 -- R2: roles ONLY for an ACTIVE row after this call; an INVITED row that stayed INVITED returns none.
 SELECT x.status, CASE WHEN x.status='ACTIVE' THEN x.portal_roles ELSE '{}' END
   INTO status, portal_roles FROM sbam.users x WHERE x.id=u.id AND x.tenant_id=t;
 activated := did_act; logged_in := did_login; email_changed := did_mail; old_email := old_mail;
 RETURN NEXT;
END $$;
```
(The three `INSERT INTO sbam.audit_log` bodies are elided above only for length; each uses the same column list as
`retire_binding_v1`, `correlation_id='mirror-login'`, tenant = `t`.)

## Grants (nothing else changes)
```sql
ALTER FUNCTION bam_auth.mirror_login_v1(text,text,text,text,boolean) OWNER TO bam_auth_owner;
REVOKE ALL ON FUNCTION bam_auth.mirror_login_v1(text,text,text,text,boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION bam_auth.mirror_login_v1(text,text,text,text,boolean) TO bam_rt_command;  -- via execute_grants()
-- owner column privileges the routine needs beyond today's (users: SELECT(id,tenant_id,keycloak_sub,status,deleted_at)):
GRANT SELECT (email, display_name, portal_roles, last_session_id, updated_at, row_version),
      UPDATE (email, display_name, status, last_session_id, last_login_at, updated_at, row_version)
   ON sbam.users TO bam_auth_owner;
GRANT SELECT (tenant_id, email, state, expires_at, deleted_at) ON sbam.invitations TO bam_auth_owner;
GRANT SELECT (tenant_id, source_kind, idp_subject, checkpoint, deleted_at) ON sbam.identity_provisioning_operations
   TO bam_auth_owner;
```
The COMMAND principal gains **no** table privilege (it already has users DML today; this routine lets a later
step REVOKE that routine-covered path — not proposed here).

## Python (after sign-off)
`SqlUserDirectory.sync` calls the routine on the auth session (replacing `_insert`/`_refresh`/`update_user_if` for the
mirror path) and returns `frozenset(portal_roles)` only when `status=='ACTIVE'` (R2). `_insert` becomes an explicit
refusal under routing (R4): `row is None` ⇒ `_deny(user,"membership missing")` + `unauthenticated()` regardless of
`via_context`. The existing provisioning-binding guard stays as defense in depth.

## The 5 PG tests (R1–R5) — `test_mirror_login_postgres.py`
1. Unverified mailbox on an INVITED row (invitation-accept origin AND admin-invite origin) ⇒ 0 activation, row stays
   INVITED, routine returns `portal_roles='{}'`, `sync()` returns no roles.
2. Verified mailbox + eligible invitation/provisioning ⇒ exactly one `INVITED→ACTIVE`, exactly one `USER_ACTIVATED`
   (+ one `LOGIN`) audit.
3. Self-registration (no row, no binding) under routing ⇒ no row returned, `sync()` refuses, 0 writes (`users` count
   unchanged).
4. Parallel first requests of one new session (N threads) ⇒ exactly one `LOGIN`, exactly one activation, no deadlock
   (single `FOR NO KEY UPDATE` row lock + conditional UPDATEs).
5. Cross-tenant: a COMMAND login of tenant B calling with tenant A's subject ⇒ no row (tenant from `caller_tenant_v1()`),
   0 writes; plus a PUBLIC/other-login `EXECUTE` denial and a column-privilege check (owner can UPDATE only the listed
   columns; no `portal_roles` UPDATE).

## Questions for RED
Q1. R3 says the metadata mirror "may" run for an unverified mailbox. I propose **email is mirrored only when
    `email_verified`** (display_name/sid/last_login unconditional) because activation is keyed on the row's email — an
    unverified claim must not be able to rewrite the address an invitation is matched against. OK, or keep R3 as written?
Q2. Eligible invitation states: `ACCEPTED`, or `PENDING` and unexpired (the admin-invite first-login case). Confirm
    PENDING belongs (otherwise an admin-invited user could never activate through the mirror).
Q3. Provisioning leg: `identity_provisioning_operations` `checkpoint IN ('ACTIVE','COMPLETE')` for this subject — matches
    the existing Python guard; confirm.
Q4. Audit action name `USER_ACTIVATED` is new (today activation emits no audit; only `LOGIN`). Any required name?
Q5. Migration number: request the next from the central owner (head 0113) once approved.

## Addendum 2026-12-13 (owner A1/A2/A4 decisions; candidate `candidate/itemb-eligibility`, NOT landed)
* Eligibility on BOTH paths: verified mailbox == invited address AND (ACCEPTED invitation | unexpired PENDING invitation | ACTIVE/COMPLETE provisioning op), one conditional UPDATE.
* Legacy `invite_user` now writes a durable PENDING invitation in the same transaction as the INVITED user (explicit Keycloak-direct mechanism: `token_hash='kc-direct:<uuid>'`,
  never 64-hex so no presented hash can redeem it; 7-day expiry; membership=false). Routed invites already create the provisioning operation.
* Single use: activation spends a PENDING invitation (-> ACCEPTED) in the same transaction (legacy Python path and inside `mirror_login_v1`). NEW GRANT (RED): owner UPDATE on invitations(state, accepted_at, updated_at, row_version) only.
* `_insert` refuses under routing explicitly. SF-13 (`guard_privileged_grant`) untouched.
* No backfill (A2): re-invite. Read-only diagnostic: `scripts/ops/orphan_invited_users.sql` (never run by this repo).
