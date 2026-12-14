# ruff: noqa: E501
"""Membership-invitation accept under the ACCOUNT authority: `bam_platform.accept_membership_v1`.

CANDIDATE for independent security review; NOT wired to any route yet.

An invitee who already has an account accepts an invitation to join ONE MORE tenant. The caller is a verified
account with NO workspace in the target tenant, so no tenant principal, lease or admin role exists for a joined
command to hold (and the invitee is by definition not a tenant admin). The authority is the account session
(migration 0107 `account_sessions`), exactly like `GET /workspaces`. Owner `bam_platform_owner`, SECURITY DEFINER,
fixed search_path, PUBLIC revoked, no dynamic SQL, bounded typed arguments, EXECUTE for ONE existing LOGIN (the
workspace/account LOGIN), never a tenant principal and never the legacy runtime role.

Steps, all in ONE transaction inside the definer:
 1. `account_authorize_v1` (internal, executable by nobody else): the account's session authority is verified NOW
    and read-only (issuer ACTIVE, identity ACTIVE, principal ACTIVE, family ACTIVE for exactly this subject,
    an `account_sessions` row that is not revoked with the captured principal epoch and family generation still
    current). A refusal raises 22023 and writes nothing.
 2. The token decides EVERYTHING else: the tenant is the invitation row's own tenant (never an argument). The row
    is locked and must be a live membership invitation: PENDING, membership, not deleted, not expired
    (server clock), and addressed to the caller's verified email (`lower(email)`, the same address check as the
    statement it replaces). Anything else RETURNS NO ROW and changes nothing, so unknown / expired / consumed /
    revoked / anonymous-kind / wrong-address tokens are indistinguishable to the caller (the API answers one 404).
 3. Pre-conditions that must NOT consume the token (checked before any write): the tenant is ACTIVE; the invitation
    names at least one portal role (`sbam-admin` / `sbam-fde` only, never `super-admin`); the account has no
    membership row in that tenant at all (an existing row, even a deactivated one, is never revived).
 4. Then, atomically: invitation PENDING->ACCEPTED, the account's own tenant-local users row (ACTIVE, exactly the
    invited portal roles, Keycloak outbox marked pending), and ONE `MEMBERSHIP_ACCEPTED` audit row. The audit
    never carries the token or its hash. There is no provider (Keycloak) effect here: the existing outbox
    (`idp_sync_pending_at`) tells Keycloak about the new roles after commit, as for every role change.
Single use is the row lock plus the state predicate: of N concurrent callers exactly one gets the row back.
"""

from sbam_api.db.platform_sql import OWNER

AUTHORIZE_SIGNATURE = "bam_platform.account_authorize_v1(text,text,text)"
MEMBERSHIP_SIGNATURE = "bam_platform.accept_membership_v1(text,text,text,text,text,text)"
MEMBERSHIP_SIGNATURES = (MEMBERSHIP_SIGNATURE,)
INTERNAL = (AUTHORIZE_SIGNATURE,)

ROUTINES_SQL = r"""
CREATE FUNCTION bam_platform.account_authorize_v1(p_issuer text, p_subject text, p_sid text)
RETURNS uuid LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE iss uuid; pid uuid; pr sbam.global_principals%ROWTYPE; fam sbam.global_session_families%ROWTYPE; os sbam.account_sessions%ROWTYPE;
BEGIN
 IF p_issuer IS NULL OR length(p_issuer) NOT BETWEEN 1 AND 2048 OR p_subject IS NULL OR length(p_subject) NOT BETWEEN 1 AND 255
  OR p_sid IS NULL OR length(p_sid) NOT BETWEEN 1 AND 255 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 SELECT issuer_id INTO iss FROM sbam.identity_issuers WHERE issuer_uri=p_issuer AND lifecycle='ACTIVE';
 SELECT x.principal_id INTO pid FROM sbam.principal_identities x WHERE x.issuer_id=iss AND x.subject=p_subject AND x.binding_state='ACTIVE';
 IF iss IS NULL OR pid IS NULL THEN RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023'; END IF;
 SELECT g.* INTO pr FROM sbam.global_principals g WHERE g.principal_id=pid;
 IF pr.account_state <> 'ACTIVE' THEN RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023'; END IF;
 SELECT f.* INTO fam FROM sbam.global_session_families f WHERE f.issuer_id=iss AND f.keycloak_sid=p_sid;
 IF NOT FOUND OR fam.principal_id <> pid OR fam.subject <> p_subject OR fam.state <> 'ACTIVE' THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 SELECT s.* INTO os FROM sbam.account_sessions s WHERE s.family_id=fam.family_id;
 IF NOT FOUND OR os.revoked OR os.principal_epoch <> pr.principal_security_epoch OR os.family_generation <> fam.family_generation THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 RETURN pid;
END $$;

CREATE FUNCTION bam_platform.accept_membership_v1(p_issuer text, p_subject text, p_sid text, p_token_hash text,
 p_email text, p_display_name text)
RETURNS TABLE(invitation_id uuid, tenant_id uuid, tenant_name text, roles text[], user_id uuid)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r record; t record; nowts timestamptz := clock_timestamp(); granted text[]; uid uuid := gen_random_uuid(); aud uuid := gen_random_uuid();
BEGIN
 IF p_token_hash IS NULL OR p_token_hash !~ '^[0-9a-f]{64}$'
  OR p_email IS NULL OR length(p_email) NOT BETWEEN 3 AND 254
  OR (p_display_name IS NOT NULL AND length(p_display_name) > 255) THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 PERFORM bam_platform.account_authorize_v1(p_issuer, p_subject, p_sid);
 SELECT i.id, i.tenant_id, i.email, i.roles INTO r
  FROM sbam.invitations i
  WHERE i.token_hash = p_token_hash AND i.membership = true AND i.deleted_at IS NULL AND i.state = 'PENDING'
    AND i.expires_at > nowts AND lower(i.email) = lower(p_email)
  FOR UPDATE;
 IF NOT FOUND THEN RETURN; END IF;
 SELECT x.id, x.name, x.status INTO t FROM sbam.tenants x WHERE x.id = r.tenant_id;
 IF NOT FOUND THEN RETURN; END IF;
 SELECT coalesce(array_agg(DISTINCT q ORDER BY q), ARRAY[]::text[]) INTO granted
  FROM unnest(r.roles) AS q WHERE q IN ('sbam-admin','sbam-fde');
 IF t.status <> 'ACTIVE' OR cardinality(granted) = 0
  OR EXISTS (SELECT 1 FROM sbam.users u WHERE u.tenant_id = r.tenant_id AND u.keycloak_sub = p_subject)
  -- tenant email-domain policy, re-checked at FINAL activation: an ineligible address stays PENDING
  OR NOT bam_platform.email_policy_eligible_v1(r.tenant_id, r.email) THEN
  RETURN;
 END IF;
 UPDATE sbam.invitations SET state='ACCEPTED', accepted_at=nowts, updated_at=nowts, row_version=row_version+1 WHERE id = r.id;
 INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,display_name,portal_roles,status,last_login_at,created_by,
   idp_sync_pending_at,idp_synced_roles,created_at,updated_at,row_version)
  VALUES(uid,r.tenant_id,p_subject,lower(p_email),p_display_name,granted,'ACTIVE',nowts,'invitation:'||r.id::text,
   nowts,ARRAY[]::text[],nowts,nowts,1);
 INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at)
  VALUES(aud,r.tenant_id,'member:'||p_subject,'MEMBERSHIP_ACCEPTED','invitation',r.id::text,
   jsonb_build_object('email',lower(p_email),'roles',to_jsonb(granted),'user_id',uid),'platform-membership',nowts);
 invitation_id := r.id; tenant_id := r.tenant_id; tenant_name := t.name; roles := granted; user_id := uid;
 RETURN NEXT;
END $$;
"""

_ALL = (*INTERNAL, *MEMBERSHIP_SIGNATURES)
_OWNERSHIP = tuple(f"ALTER FUNCTION {s} OWNER TO {OWNER}" for s in _ALL) + tuple(
    f"REVOKE ALL ON FUNCTION {s} FROM PUBLIC" for s in _ALL
)


def membership_ddl() -> tuple[str, ...]:
    """Maintenance recipe, run after `platform_ddl()`, `operator_ddl()`, `account_ddl()` and `accept_ddl()`.
    The owner gets only the column privileges the routines use."""
    return (
        f"GRANT SELECT(id,tenant_id,email,roles,membership,state,token_hash,expires_at,deleted_at,row_version),"
        f"UPDATE(state,accepted_at,updated_at,row_version) ON sbam.invitations TO {OWNER}",
        f"GRANT SELECT(id,name,status) ON sbam.tenants TO {OWNER}",
        f"GRANT SELECT(tenant_id,keycloak_sub), INSERT ON sbam.users TO {OWNER}",
        f"GRANT INSERT ON sbam.audit_log TO {OWNER}",
        ROUTINES_SQL,
        *_OWNERSHIP,
    )


def membership_grants(login: str) -> tuple[str, ...]:
    """EXECUTE on the public routine for ONE existing LOGIN. `account_authorize_v1` is internal: nobody else."""
    return (
        f"GRANT USAGE ON SCHEMA bam_platform TO {login}",
        *(f"GRANT EXECUTE ON FUNCTION {s} TO {login}" for s in MEMBERSHIP_SIGNATURES),
    )
