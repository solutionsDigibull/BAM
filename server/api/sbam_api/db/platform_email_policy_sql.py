# ruff: noqa: E501, S608
"""Tenant email-domain policy routines (RED packet P1). NOT YET RUN AGAINST POSTGRES.

* `bam_platform.email_policy_eligible_v1(tenant uuid, email text) -> boolean` and the byte-identical
  `bam_auth.email_policy_eligible_v1` (one template, two schemas, so each installer family stays
  self-sufficient: the platform interface and the joined-command interface are installed independently):
  INTERNAL. Owned by that schema's owner, called only by that owner's activation routines
  (`accept_invitation_v1`, `accept_membership_v1` / `mirror_login_v1`) and by `email_policy_check_v1`;
  never granted to a login or runtime group. Platform denylist first, then the tenant mode: no policy row or `any` admits,
  `allowlist` admits only an exact stored domain. Anything not a plain A-label domain is NOT eligible.
  It never raises on a bad address (false); a lock or lookup error propagates so the caller's
  transaction aborts: fail closed, nothing activates on a failed check.
* `bam_auth.email_policy_check_v1(email text) -> boolean`: the tenant COMMAND group's invite-time check.
  The tenant is `bam_auth.caller_tenant_v1()`, never an argument.
* `bam_auth.email_policy_read_v1()` and `bam_auth.email_policy_impact_v1()` (ASSUMPTION beyond Q6's two
  routines, needed because the policy tables are SECURITY_AUTHORITY: the routed admin GET and the
  impact listing have no other way to read them): tenant from `caller_tenant_v1()`, read-only, the
  impact list is capped at 1000 and never changes a row.
* `bam_auth.email_policy_update_v1(mode, domains[], kinds[], expected_version, actor, correlation)`:
  the ONLY writer. Replaces the tenant's policy atomically with its audit row, under `If-Match`
  (expected version 0 = no row yet), one opaque refusal (SQLSTATE SBAUT). The caller (joined command)
  has already authorised the ADMIN role and the privileged step-up; the routine cannot see the token.

Concurrency (RED packet §4, §8): every check takes a per-tenant SHARED transaction advisory lock and
`FOR SHARE` on the policy row when one exists; the update takes the EXCLUSIVE advisory lock and
`FOR UPDATE`. The advisory lock closes the case the row lock cannot: no policy row yet, a first
`allowlist` save racing an activation. An activation that holds the shared lock commits before a
policy change takes effect, and an activation that starts after it sees the new policy.

The activation routines (`accept_invitation_v1`, `accept_membership_v1`, `mirror_login_v1`) call their
schema's eligibility copy at the final transition; see their sources. `tenancy.provisioning` installs
the copies with each routine family and `install_email_policy_authority` upgrades installed databases.
"""

import re

from sbam_api.db.auth_write_sql import OWNER as AUTH_OWNER
from sbam_api.db.platform_sql import OWNER as PLATFORM_OWNER

SQLSTATE = "SBAUT"
ELIGIBLE_SIGNATURE = "bam_platform.email_policy_eligible_v1(uuid,text)"
AUTH_ELIGIBLE_SIGNATURE = "bam_auth.email_policy_eligible_v1(uuid,text)"
CHECK_SIGNATURE = "bam_auth.email_policy_check_v1(text)"
UPDATE_SIGNATURE = "bam_auth.email_policy_update_v1(text,text[],text[],integer,text,text)"
READ_SIGNATURE = "bam_auth.email_policy_read_v1()"
IMPACT_SIGNATURE = "bam_auth.email_policy_impact_v1()"
SIGNATURES = (
    ELIGIBLE_SIGNATURE,
    AUTH_ELIGIBLE_SIGNATURE,
    CHECK_SIGNATURE,
    UPDATE_SIGNATURE,
    READ_SIGNATURE,
    IMPACT_SIGNATURE,
)

# A top-level label that is all digits is never a name (it would make `1.2.3.4` a domain).
_NUMERIC_TLD = r"\.[0-9]+$"
_SHAPE = r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$"

_ELIGIBLE_TEMPLATE = rf"""
CREATE FUNCTION @SCHEMA@.email_policy_eligible_v1(p_tenant uuid, p_email text)
RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE d text; m text;
BEGIN
 IF p_tenant IS NULL OR p_email IS NULL OR length(p_email) NOT BETWEEN 3 AND 254 THEN RETURN false; END IF;
 IF p_email !~ '^.+@[^@]*$' THEN RETURN false; END IF;  -- a non-empty local part before the last @
 d := lower(substring(p_email from '@([^@]*)$'));
 IF d IS NULL OR length(d) > 253 OR d !~ '{_SHAPE}' OR d ~ '{_NUMERIC_TLD}' THEN RETURN false; END IF;
 IF EXISTS (SELECT 1 FROM sbam.platform_email_policy x WHERE x.domain = d) THEN RETURN false; END IF;
 PERFORM pg_advisory_xact_lock_shared(hashtextextended('bam.email_policy:' || p_tenant::text, 0));
 SELECT x.mode INTO m FROM sbam.tenant_email_policy x
  WHERE x.tenant_id = p_tenant AND x.deleted_at IS NULL FOR SHARE;
 IF NOT FOUND OR m = 'any' THEN RETURN true; END IF;
 RETURN EXISTS (SELECT 1 FROM sbam.tenant_email_domain x
                 WHERE x.tenant_id = p_tenant AND x.domain = d AND x.deleted_at IS NULL);
END $$;
"""
ELIGIBLE_SQL = _ELIGIBLE_TEMPLATE.replace("@SCHEMA@", "bam_platform")
AUTH_ELIGIBLE_SQL = _ELIGIBLE_TEMPLATE.replace("@SCHEMA@", "bam_auth")

CHECK_SQL = """
CREATE FUNCTION bam_auth.email_policy_check_v1(p_email text)
RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 RETURN bam_auth.email_policy_eligible_v1(bam_auth.caller_tenant_v1(), p_email);
END $$;
"""

UPDATE_SQL = rf"""
CREATE FUNCTION bam_auth.email_policy_update_v1(
 p_mode text, p_domains text[], p_kinds text[], p_expected_version integer, p_actor text, p_correlation text)
RETURNS TABLE(o_version integer)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; nowts timestamptz := clock_timestamp(); cur record; before_doms jsonb; after_doms jsonb; v integer; i integer;
BEGIN
 IF p_mode IS NULL OR p_mode NOT IN ('any','allowlist')
  OR p_domains IS NULL OR p_kinds IS NULL
  OR coalesce(cardinality(p_domains),0) <> coalesce(cardinality(p_kinds),0)
  OR coalesce(cardinality(p_domains),0) > 500
  OR p_expected_version IS NULL OR p_expected_version < 0
  OR p_actor IS NULL OR length(p_actor) NOT BETWEEN 1 AND 255
  OR p_correlation IS NULL OR length(p_correlation) NOT BETWEEN 1 AND 128 THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='{SQLSTATE}';
 END IF;
 FOR i IN 1 .. coalesce(cardinality(p_domains),0) LOOP
  IF p_domains[i] IS NULL OR length(p_domains[i]) > 253 OR p_domains[i] !~ '{_SHAPE}' OR p_domains[i] ~ '{_NUMERIC_TLD}'
   OR p_kinds[i] IS NULL OR p_kinds[i] NOT IN ('public','company') THEN
   RAISE EXCEPTION 'authority refused' USING ERRCODE='{SQLSTATE}';
  END IF;
 END LOOP;
 IF (SELECT count(DISTINCT d) FROM unnest(p_domains) AS d) <> coalesce(cardinality(p_domains),0) THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='{SQLSTATE}';
 END IF;
 t := bam_auth.caller_tenant_v1();
 PERFORM pg_advisory_xact_lock(hashtextextended('bam.email_policy:' || t::text, 0));
 SELECT x.id, x.mode, x.row_version INTO cur FROM sbam.tenant_email_policy x
  WHERE x.tenant_id = t AND x.deleted_at IS NULL FOR UPDATE;
 IF NOT FOUND THEN
  IF p_expected_version <> 0 THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='{SQLSTATE}'; END IF;
 ELSIF cur.row_version <> p_expected_version THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='{SQLSTATE}';
 END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('domain', x.domain, 'kind', x.kind) ORDER BY x.domain), '[]'::jsonb)
  INTO before_doms FROM sbam.tenant_email_domain x WHERE x.tenant_id = t AND x.deleted_at IS NULL;
 DELETE FROM sbam.tenant_email_domain x WHERE x.tenant_id = t;
 INSERT INTO sbam.tenant_email_domain(id,tenant_id,domain,kind,created_by,created_at,updated_at,row_version)
  SELECT gen_random_uuid(), t, d.domain, d.kind, p_actor, nowts, nowts, 1
  FROM unnest(p_domains, p_kinds) AS d(domain, kind);
 IF cur.id IS NULL THEN
  INSERT INTO sbam.tenant_email_policy(id,tenant_id,mode,created_by,created_at,updated_at,row_version)
   VALUES (gen_random_uuid(), t, p_mode, p_actor, nowts, nowts, 1) RETURNING sbam.tenant_email_policy.row_version INTO v;
 ELSE
  UPDATE sbam.tenant_email_policy x SET mode = p_mode, updated_at = nowts, row_version = x.row_version + 1
   WHERE x.id = cur.id AND x.tenant_id = t RETURNING x.row_version INTO v;
 END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('domain', d.domain, 'kind', d.kind) ORDER BY d.domain), '[]'::jsonb)
  INTO after_doms FROM unnest(p_domains, p_kinds) AS d(domain, kind);
 INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,before,after,correlation_id,at)
  VALUES (gen_random_uuid(), t, p_actor, 'EMAIL_POLICY_UPDATED', 'tenant_email_policy', t::text,
   jsonb_build_object('mode', coalesce(cur.mode, 'any'), 'domains', before_doms),
   jsonb_build_object('mode', p_mode, 'domains', after_doms), p_correlation, nowts);
 o_version := v;
 RETURN NEXT;
END $$;
"""

READ_SQL = """
CREATE FUNCTION bam_auth.email_policy_read_v1()
RETURNS TABLE(o_mode text, o_version integer, o_domain text, o_kind text, o_added_at timestamptz)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid;
BEGIN
 t := bam_auth.caller_tenant_v1();
 RETURN QUERY
  SELECT coalesce(p.mode, 'any')::text, coalesce(p.row_version, 0), d.domain::text, d.kind::text, d.created_at
   FROM (SELECT 1) one
   LEFT JOIN sbam.tenant_email_policy p ON p.tenant_id = t AND p.deleted_at IS NULL
   LEFT JOIN sbam.tenant_email_domain d ON d.tenant_id = t AND d.deleted_at IS NULL AND p.id IS NOT NULL
   ORDER BY d.domain;
END $$;
"""

IMPACT_SQL = """
CREATE FUNCTION bam_auth.email_policy_impact_v1()
RETURNS TABLE(o_kind text, o_id uuid, o_email text, o_state text)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid;
BEGIN
 t := bam_auth.caller_tenant_v1();
 RETURN QUERY
  (SELECT 'invitation'::text, i.id, i.email::text, i.state::text FROM sbam.invitations i
    WHERE i.tenant_id = t AND i.deleted_at IS NULL AND i.state = 'PENDING'
      AND NOT bam_auth.email_policy_eligible_v1(t, i.email)
    UNION ALL
   SELECT 'member'::text, u.id, u.email::text, u.status::text FROM sbam.users u
    WHERE u.tenant_id = t AND u.deleted_at IS NULL AND u.status IN ('ACTIVE', 'INVITED')
      AND NOT bam_auth.email_policy_eligible_v1(t, u.email))
  ORDER BY 1, 4, 3 LIMIT 1000;
END $$;
"""

_OWNERSHIP = (
    f"ALTER FUNCTION {CHECK_SIGNATURE} OWNER TO {AUTH_OWNER}",
    f"ALTER FUNCTION {UPDATE_SIGNATURE} OWNER TO {AUTH_OWNER}",
    f"ALTER FUNCTION {READ_SIGNATURE} OWNER TO {AUTH_OWNER}",
    f"ALTER FUNCTION {IMPACT_SIGNATURE} OWNER TO {AUTH_OWNER}",
    f"ALTER FUNCTION {AUTH_ELIGIBLE_SIGNATURE} OWNER TO {AUTH_OWNER}",
    *(
        f"REVOKE ALL ON FUNCTION {s} FROM PUBLIC"
        for s in (
            AUTH_ELIGIBLE_SIGNATURE,
            CHECK_SIGNATURE,
            UPDATE_SIGNATURE,
            READ_SIGNATURE,
            IMPACT_SIGNATURE,
        )
    ),
)

# Registry source: every routine this module owns (the platform copy is installed by the platform family).
ROUTINES_SQL = ELIGIBLE_SQL + AUTH_ELIGIBLE_SQL + CHECK_SQL + UPDATE_SQL + READ_SQL + IMPACT_SQL


def platform_eligibility_ddl() -> tuple[str, ...]:
    """For `install_invitation_accept` / `install_membership_accept`: the platform copy, before the accept
    routines. Idempotent (CREATE OR REPLACE keeps owner and ACL). Needs `bam_platform_owner`."""
    return (
        f"GRANT USAGE ON SCHEMA sbam TO {PLATFORM_OWNER}",
        f"GRANT SELECT (domain) ON sbam.platform_email_policy TO {PLATFORM_OWNER}",
        f"GRANT SELECT (tenant_id, mode, deleted_at), UPDATE (updated_at) ON sbam.tenant_email_policy TO {PLATFORM_OWNER}",
        f"GRANT SELECT (tenant_id, domain, deleted_at) ON sbam.tenant_email_domain TO {PLATFORM_OWNER}",
        replace_sql(ELIGIBLE_SQL),
        f"ALTER FUNCTION {ELIGIBLE_SIGNATURE} OWNER TO {PLATFORM_OWNER}",
        f"REVOKE ALL ON FUNCTION {ELIGIBLE_SIGNATURE} FROM PUBLIC",
    )


def email_policy_ddl() -> tuple[str, ...]:
    """Maintenance recipe for the `bam_auth` family (needs `bam_auth_owner` and `caller_tenant_v1`): exact
    column privileges (the share lock needs one UPDATE column on the policy table), the eligibility copy,
    the tenant check and the update routine; no PUBLIC. EXECUTE grants are separate (`execute_grants`).
    """
    return (
        f"GRANT USAGE ON SCHEMA sbam TO {AUTH_OWNER}",
        f"GRANT SELECT (domain) ON sbam.platform_email_policy TO {AUTH_OWNER}",
        f"GRANT SELECT, INSERT, UPDATE (mode, updated_at, row_version) ON sbam.tenant_email_policy TO {AUTH_OWNER}",
        f"GRANT SELECT, INSERT, DELETE ON sbam.tenant_email_domain TO {AUTH_OWNER}",
        f"GRANT SELECT (id, tenant_id, email, state, deleted_at) ON sbam.invitations TO {AUTH_OWNER}",
        f"GRANT SELECT (id, tenant_id, email, status, deleted_at) ON sbam.users TO {AUTH_OWNER}",
        f"GRANT INSERT ON sbam.audit_log TO {AUTH_OWNER}",
        replace_sql(AUTH_ELIGIBLE_SQL),
        replace_sql(CHECK_SQL),
        replace_sql(UPDATE_SQL),
        replace_sql(READ_SQL),
        replace_sql(IMPACT_SQL),
        *_OWNERSHIP,
    )


def execute_grants(group: str) -> tuple[str, ...]:
    """EXECUTE for the tenant COMMAND runtime group (check, update) ONLY. Never PUBLIC, READ, PRIVATE or JOB."""
    return (
        f"GRANT USAGE ON SCHEMA bam_auth TO {group}",
        f"GRANT EXECUTE ON FUNCTION {CHECK_SIGNATURE} TO {group}",
        f"GRANT EXECUTE ON FUNCTION {UPDATE_SIGNATURE} TO {group}",
        f"GRANT EXECUTE ON FUNCTION {READ_SIGNATURE} TO {group}",
        f"GRANT EXECUTE ON FUNCTION {IMPACT_SIGNATURE} TO {group}",
    )


_CREATE = re.compile(r"CREATE\s+FUNCTION\b", re.I)


def replace_sql(create_sql: str) -> str:
    """`CREATE OR REPLACE` form of a reviewed routine source: keeps owner, ACL and grants."""
    return _CREATE.sub("CREATE OR REPLACE FUNCTION", create_sql)
