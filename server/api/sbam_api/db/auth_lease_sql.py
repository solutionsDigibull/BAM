# ruff: noqa: E501
"""Reviewed lease-mutation routine (replaces direct COMMAND UPDATE/INSERT on the lease and journal).

`bam_auth.apply_lease_mutation_v1` is the ONLY way the joined customer command changes a session lease and
appends its immutable operation journal row. SECURITY DEFINER, owner `bam_auth_owner`, fixed search_path,
PUBLIC revoked, EXECUTE to the joined-command runtime groups only (bam_rt_command and bam_rt_private; provisioning.py). It re-derives the tenant from the caller's own
fixed LOGIN, locks admission (SHARE) then lease (UPDATE) in the approved order, and refuses (SBAUT) unless:
the lease is exactly the one the caller loaded (id, admission, actor, client, generations, deployment,
recovery generation, row_version, not deleted); the version advances by exactly one; activity and
observation move only forward and activity never passes the observation; every limit is positive and can
only SHRINK; no timestamp may lie beyond the DB clock (5 s skew); the stored fingerprint is
sha256(tenant:actor:lease:operation:caller fingerprint); a revoked lease stays revoked; a non-revoking transition requires a live admission; revocation
carries a known terminal reason and a live lease carries none; the journal context is the tenant or a
project and the outcome is allow/deny. A journal row for the same operation id is unique (replay safe).
"""

OWNER = "bam_auth_owner"
LEASE_SIGNATURE = (
    "bam_auth.apply_lease_mutation_v1(uuid,uuid,uuid,integer,text,bigint,bigint,text,bigint,"
    "timestamptz,timestamptz,integer,integer,integer,integer,boolean,text,integer,"
    "text,text,text,text,text,bigint,timestamptz,timestamptz)"
)

LEASE_SQL = r"""
CREATE FUNCTION bam_auth.apply_lease_mutation_v1(
 p_lease uuid, p_admission uuid, p_actor uuid, p_expected integer, p_client text,
 p_auth_generation bigint, p_grant_epoch bigint, p_deployment text, p_recovery bigint,
 p_last_interactive timestamptz, p_observed timestamptz, p_idle integer, p_absolute integer,
 p_token integer, p_step_up integer, p_revoked boolean, p_terminal text, p_new_version integer,
 p_operation_id text, p_fingerprint text, p_context_key text, p_outcome text, p_reason text,
 p_result_revision bigint, p_result_expires timestamptz, p_deny_until timestamptz)
RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; fp text; adm sbam.customer_session_admissions%ROWTYPE; cur sbam.customer_session_leases%ROWTYPE;
BEGIN
 t := bam_auth.caller_tenant_v1();
 IF p_lease IS NULL OR p_admission IS NULL OR p_actor IS NULL OR p_operation_id IS NULL
  OR p_fingerprint !~ '^[0-9a-f]{64}$' OR p_new_version IS DISTINCT FROM p_expected+1
  OR p_idle<=0 OR p_absolute<=0 OR p_token<=0 OR p_step_up<=0
  OR p_outcome NOT IN ('allow','deny')
  OR (p_context_key<>'tenant' AND p_context_key !~ '^project:[0-9a-f-]{36}$')
  OR p_deny_until IS NULL OR p_observed IS NULL OR p_last_interactive IS NULL
  OR (p_revoked AND p_terminal NOT IN ('revoked','binding_changed','no_current_grant','absolute_expired',
      'idle_expired','generation_superseded','admission_revoked','recovery_changed'))
  OR (NOT p_revoked AND p_terminal IS NOT NULL) THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 SELECT a.* INTO adm FROM sbam.customer_session_admissions a
  WHERE a.tenant_id=t AND a.id=p_admission AND a.actor_id=p_actor FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;
 SELECT l.* INTO cur FROM sbam.customer_session_leases l
  WHERE l.tenant_id=t AND l.id=p_lease AND l.admission_id=p_admission AND l.actor_id=p_actor
    AND l.row_version=p_expected AND l.client_id=p_client AND l.auth_generation=p_auth_generation
    AND l.grant_epoch=p_grant_epoch AND l.deployment_id=p_deployment
    AND l.recovery_generation=p_recovery AND l.deleted_at IS NULL FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT'; END IF;
 IF p_observed < cur.observed_at OR p_last_interactive < cur.last_interactive_at
  OR p_last_interactive > p_observed
  OR p_observed > clock_timestamp() + interval '5 seconds'  -- never beyond the DB clock (idle timeout)
  OR p_idle > cur.idle_seconds OR p_absolute > cur.absolute_seconds
  OR p_token > cur.token_seconds OR p_step_up > cur.step_up_seconds
  OR (cur.revoked AND NOT p_revoked)
  OR (NOT p_revoked AND adm.revoked) THEN
  RAISE EXCEPTION 'authority refused' USING ERRCODE='SBAUT';
 END IF;
 -- the journal fingerprint is BOUND to the verified tenant/actor/lease/operation, never stored raw: a
 -- COMMAND cannot plant a fingerprint that another actor's, lease's or operation's replay would trust
 fp := encode(sha256(convert_to(t::text||':'||p_actor::text||':'||p_lease::text||':'||p_operation_id
  ||':'||p_fingerprint,'UTF8')),'hex');
 UPDATE sbam.customer_session_leases SET last_interactive_at=p_last_interactive, observed_at=p_observed,
  idle_seconds=p_idle, absolute_seconds=p_absolute, token_seconds=p_token, step_up_seconds=p_step_up,
  revoked=p_revoked, terminal_reason=p_terminal, row_version=p_new_version, updated_at=clock_timestamp()
  WHERE tenant_id=t AND id=p_lease;
 INSERT INTO sbam.customer_session_operations(id,tenant_id,actor_id,operation_id,fingerprint,context_key,
  result_outcome,result_reason,result_revision,result_expires_at,result_idle_seconds,
  result_absolute_seconds,result_token_seconds,result_step_up_seconds,deny_until,row_version,
  created_at,updated_at)
  VALUES(gen_random_uuid(),t,p_actor,p_operation_id,fp,p_context_key,p_outcome,p_reason,
   p_result_revision,p_result_expires,p_idle,p_absolute,p_token,p_step_up,p_deny_until,1,
   p_observed,p_observed);
END $$;
ALTER FUNCTION bam_auth.apply_lease_mutation_v1(uuid,uuid,uuid,integer,text,bigint,bigint,text,bigint,timestamptz,timestamptz,integer,integer,integer,integer,boolean,text,integer,text,text,text,text,text,bigint,timestamptz,timestamptz) OWNER TO bam_auth_owner;
REVOKE ALL ON FUNCTION bam_auth.apply_lease_mutation_v1(uuid,uuid,uuid,integer,text,bigint,bigint,text,bigint,timestamptz,timestamptz,integer,integer,integer,integer,boolean,text,integer,text,text,text,text,text,bigint,timestamptz,timestamptz) FROM PUBLIC;
"""


def lease_ddl() -> tuple[str, ...]:
    return (LEASE_SQL,)


# Delivery model: the routine is created ONCE per database by `install_joined_command_interface`
# (never silently replaced). A reviewed BODY change reaches an existing database only through the explicit
# maintenance step `provisioning.upgrade_lease_routine` (CREATE OR REPLACE keeps owner, ACL and grants), and
# `lease_body_current` lets a startup/maintenance probe prove the running body IS the reviewed source.
LEASE_REPLACE_SQL = LEASE_SQL.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def lease_reviewed_body() -> str:
    start = LEASE_SQL.index("AS $$") + len("AS $$")
    return LEASE_SQL[start : LEASE_SQL.rindex("$$;")]


def lease_body_current(connection: object) -> bool:
    """True only when the installed routine's body is byte-identical to the reviewed source."""
    row = connection.exec_driver_sql(  # type: ignore[attr-defined]
        "SELECT prosrc FROM pg_proc WHERE oid = to_regprocedure(%s)", (LEASE_SIGNATURE,)
    ).first()
    return row is not None and row[0] == lease_reviewed_body()


def lease_body_matches(session: object) -> bool:
    """Boundary form of `lease_body_current` for a (non-owner) runtime session: pg_proc is world-readable;
    only a sha256 digest compare of the body (the text between the $$ delimiters) runs, so nothing but a boolean leaves the database.
    """
    row = session.execute(  # type: ignore[attr-defined]
        __import__("sqlalchemy").text(
            "SELECT encode(sha256(convert_to(prosrc, 'UTF8')), 'hex') = :digest FROM pg_proc WHERE oid = to_regprocedure(:sig)"
        ),
        {
            "digest": __import__("hashlib").sha256(lease_reviewed_body().encode()).hexdigest(),
            "sig": LEASE_SIGNATURE,
        },
    ).first()
    return bool(row is not None and row[0] is True)
