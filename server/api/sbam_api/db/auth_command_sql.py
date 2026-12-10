"""Disabled exact SQL surface for the trusted authentication-command component.

This module emits frozen DDL, never installs it, creates roles, grants a caller or calls
SQL. C0 is credential scope only, not a human identity assertion or business ALLOW.
"""

OWNER = "bam_auth_owner"
CREDENTIAL_SIGNATURE = "bam_auth.assert_credential_v1(uuid,bigint,text,oid,text)"
# No human/session/registration/revocation routine has been implemented/approved here.
AUTHORITY_ROUTINE_SIGNATURES: tuple[str, ...] = ()

CREDENTIAL_SQL = r"""
CREATE FUNCTION bam_auth.assert_credential_v1(
 p_tenant uuid,p_generation bigint,p_login text,p_role_oid oid,p_database text)
RETURNS TABLE(role_oid oid,login text,database_name text,tenant_id uuid,
 credential_generation bigint,purpose text,backend_pid integer,transaction_id xid8,
 checked_at timestamptz,binding_valid_until timestamptz)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
DECLARE binding_row record; observed_oid oid; binding_created timestamptz;
 binding_until timestamptz; binding_state text; checked_clock timestamptz;
 root_xid xid8;
BEGIN
 IF p_tenant IS NULL OR p_tenant='00000000-0000-0000-0000-000000000000'::uuid
  OR p_generation IS NULL OR p_generation < 1
  OR p_login IS NULL OR p_login !~ '^[a-z][a-z0-9_]{0,62}$'
  OR p_role_oid IS NULL OR p_role_oid=0
  OR p_database IS NULL OR p_database !~ '^[a-z][a-z0-9_]{0,62}$' THEN
  RAISE EXCEPTION 'authentication credential scope unavailable' USING ERRCODE='28000';
 END IF;
 -- Existing protected helper takes the registry SHARE guard FIRST, then rechecks
 -- actual role flags/ownership, mapping state and wall clock after any wait.
 SELECT * INTO binding_row FROM bam_guard.tenant_binding();
 IF NOT FOUND THEN
  RAISE EXCEPTION 'authentication credential scope unavailable' USING ERRCODE='28000';
 END IF;
 SELECT r.oid INTO observed_oid FROM pg_catalog.pg_roles r WHERE r.rolname=session_user;
 IF observed_oid IS DISTINCT FROM p_role_oid
  OR session_user::text IS DISTINCT FROM p_login
  OR current_database()::text IS DISTINCT FROM p_database
  OR binding_row.tenant_id IS DISTINCT FROM p_tenant
  OR binding_row.credential_generation IS DISTINCT FROM p_generation
  OR binding_row.purpose IS DISTINCT FROM 'command'::text THEN
  RAISE EXCEPTION 'authentication credential scope unavailable' USING ERRCODE='28000';
 END IF;
 -- The helper's already-held C0 lock prevents retirement; this read does not
 -- acquire a new parent or infer authority from a GUC. Recheck expiry at return.
 SELECT b.created_at,b.valid_until,b.state
 INTO binding_created,binding_until,binding_state
 FROM bam_guard.principal_bindings b WHERE b.role_oid=observed_oid;
 IF NOT FOUND THEN
  RAISE EXCEPTION 'authentication credential scope unavailable' USING ERRCODE='28000';
 END IF;
 root_xid := pg_current_xact_id();
 checked_clock := clock_timestamp();
 IF binding_state IS DISTINCT FROM 'ACTIVE'::text
  OR NOT isfinite(binding_created) OR NOT isfinite(binding_until)
  OR checked_clock < binding_created OR checked_clock >= binding_until THEN
  RAISE EXCEPTION 'authentication credential scope unavailable' USING ERRCODE='28000';
 END IF;
 RETURN QUERY SELECT observed_oid,session_user::text,current_database()::text,
  binding_row.tenant_id,binding_row.credential_generation,binding_row.purpose,
  pg_backend_pid(),root_xid,checked_clock,binding_until;
END $$;
ALTER FUNCTION bam_auth.assert_credential_v1(uuid,bigint,text,oid,text)
 OWNER TO bam_auth_owner;
REVOKE ALL ON FUNCTION bam_auth.assert_credential_v1(uuid,bigint,text,oid,text) FROM PUBLIC;
"""


def credential_ddl() -> tuple[str, ...]:
    """Frozen caller-owned-transaction recipe, no caller EXECUTE grants.

    Maintenance must validate a clean limited NOLOGIN owner, exact dependencies and
    default ACLs before this recipe. Never silently CREATE OR REPLACE existing objects.
    """
    return (
        "CREATE SCHEMA bam_auth AUTHORIZATION bam_auth_owner",
        "REVOKE ALL ON SCHEMA bam_auth FROM PUBLIC",
        "ALTER DEFAULT PRIVILEGES FOR ROLE bam_auth_owner REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC",
        "GRANT USAGE ON SCHEMA bam_guard TO bam_auth_owner",
        "GRANT EXECUTE ON FUNCTION bam_guard.tenant_binding() TO bam_auth_owner",
        "GRANT SELECT(role_oid,created_at,valid_until,state) "
        "ON bam_guard.principal_bindings TO bam_auth_owner",
        CREDENTIAL_SQL,
    )


# --- PRIVATE purpose: the same C0 proof, a separate routine ------------------------------------
# A PRIVATE-purpose principal (the private actor stores: assistant threads, connections) runs its
# commands in the SAME joined transaction model as COMMAND, so a revocation is atomic with the
# private write. It gets its OWN credential routine (below) instead of a loosened COMMAND routine:
# `assert_credential_v1` stays frozen to 'command'; this one is the identical body, bound to
# 'private'. Each purpose can therefore prove ONLY its own binding, and READ/JOB prove neither.
PRIVATE_CREDENTIAL_SIGNATURE = "bam_auth.assert_private_credential_v1(uuid,bigint,text,oid,text)"
PRIVATE_CREDENTIAL_SQL = CREDENTIAL_SQL.replace(
    "assert_credential_v1", "assert_private_credential_v1"
).replace("'command'::text", "'private'::text")


def private_credential_ddl() -> tuple[str, ...]:
    """The PRIVATE C0 routine on top of an installed central authority + COMMAND C0 (the schema,
    owner and dependency grants already exist). No caller EXECUTE grant here."""
    return (PRIVATE_CREDENTIAL_SQL,)
