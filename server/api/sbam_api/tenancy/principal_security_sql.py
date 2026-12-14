"""Protected fixed-LOGIN registry installation, never auto-run by app startup.

Installation requires a separately approved maintenance connection. Roles/passwords are
not created or read here. The caller must supply an existing clean NOLOGIN owner; an
existing schema is a refusal, not an invitation to adopt/replace somebody else's objects.
"""

from sqlalchemy import Connection

OWNER = "bam_guard_owner"

INSTALL_SQL = r"""
CREATE SCHEMA bam_guard AUTHORIZATION bam_guard_owner;
REVOKE ALL ON SCHEMA bam_guard FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE bam_guard_owner
 REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
CREATE TABLE bam_guard.principal_bindings (
 role_oid oid PRIMARY KEY,
 role_name text NOT NULL UNIQUE CHECK (role_name ~ '^[a-z][a-z0-9_]{0,62}$'),
 tenant_id uuid NOT NULL CHECK (tenant_id <> '00000000-0000-0000-0000-000000000000'),
 credential_generation bigint NOT NULL CHECK (credential_generation > 0),
 purpose text NOT NULL CHECK (purpose IN ('read','job','command','private')),
 state text NOT NULL CHECK (state IN ('ACTIVE','RETIRED')),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 valid_until timestamptz NOT NULL CHECK (isfinite(valid_until)),
 retired_at timestamptz,
 last_operation_id uuid NOT NULL UNIQUE
  CHECK (last_operation_id <> '00000000-0000-0000-0000-000000000000'),
 UNIQUE(tenant_id,purpose,credential_generation),
 CHECK (valid_until > created_at),
 CHECK ((state='ACTIVE' AND retired_at IS NULL) OR
        (state='RETIRED' AND retired_at IS NOT NULL
         AND isfinite(retired_at) AND retired_at >= created_at))
);
CREATE TABLE bam_guard.principal_events (
 operation_id uuid PRIMARY KEY,
 role_oid oid NOT NULL REFERENCES bam_guard.principal_bindings(role_oid) ON DELETE RESTRICT,
 role_name text NOT NULL,
 tenant_id uuid NOT NULL,
 credential_generation bigint NOT NULL,
 purpose text NOT NULL,
 event_kind text NOT NULL CHECK (event_kind IN ('REGISTER','RETIRE')),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 operator_name name NOT NULL DEFAULT session_user
);
ALTER TABLE bam_guard.principal_bindings OWNER TO bam_guard_owner;
ALTER TABLE bam_guard.principal_events OWNER TO bam_guard_owner;
CREATE INDEX principal_bindings_tenant_generation
 ON bam_guard.principal_bindings(tenant_id,purpose,credential_generation);
CREATE INDEX principal_events_role_time ON bam_guard.principal_events(role_oid,occurred_at);
REVOKE ALL ON ALL TABLES IN SCHEMA bam_guard FROM PUBLIC;

CREATE FUNCTION bam_guard.reject_evidence_change() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN RAISE EXCEPTION 'principal evidence is immutable' USING ERRCODE='23514'; END $$;
CREATE TRIGGER principal_events_immutable BEFORE UPDATE OR DELETE
 ON bam_guard.principal_events FOR EACH ROW EXECUTE FUNCTION bam_guard.reject_evidence_change();
CREATE TRIGGER principal_events_no_truncate BEFORE TRUNCATE
 ON bam_guard.principal_events FOR EACH STATEMENT
 EXECUTE FUNCTION bam_guard.reject_evidence_change();
CREATE TRIGGER principal_bindings_no_delete BEFORE DELETE
 ON bam_guard.principal_bindings FOR EACH ROW EXECUTE FUNCTION bam_guard.reject_evidence_change();
CREATE TRIGGER principal_bindings_no_truncate BEFORE TRUNCATE
 ON bam_guard.principal_bindings FOR EACH STATEMENT
 EXECUTE FUNCTION bam_guard.reject_evidence_change();

CREATE FUNCTION bam_guard.binding_transition() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF TG_OP='UPDATE' THEN
  IF ROW(NEW.role_oid,NEW.role_name,NEW.tenant_id,NEW.credential_generation,NEW.purpose,
         NEW.created_at,NEW.valid_until)
    IS DISTINCT FROM
     ROW(OLD.role_oid,OLD.role_name,OLD.tenant_id,OLD.credential_generation,OLD.purpose,
         OLD.created_at,OLD.valid_until)
     OR OLD.state <> 'ACTIVE' OR NEW.state <> 'RETIRED'
     OR NEW.retired_at IS NULL OR NEW.last_operation_id=OLD.last_operation_id THEN
   RAISE EXCEPTION 'principal binding transition refused' USING ERRCODE='23514';
  END IF;
 ELSIF NEW.state <> 'ACTIVE' OR NEW.retired_at IS NOT NULL THEN
  RAISE EXCEPTION 'invalid initial principal state' USING ERRCODE='23514';
 END IF;
 INSERT INTO bam_guard.principal_events
  (operation_id,role_oid,role_name,tenant_id,credential_generation,purpose,event_kind)
 VALUES (NEW.last_operation_id,NEW.role_oid,NEW.role_name,NEW.tenant_id,
         NEW.credential_generation,NEW.purpose,CASE TG_OP WHEN 'INSERT' THEN 'REGISTER'
         ELSE 'RETIRE' END);
 RETURN NEW;
END $$;
CREATE TRIGGER principal_binding_transition AFTER INSERT OR UPDATE
 ON bam_guard.principal_bindings FOR EACH ROW EXECUTE FUNCTION bam_guard.binding_transition();

CREATE FUNCTION bam_guard.runtime_membership_ok(p_role oid,p_purpose text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 -- A tenant LOGIN may be a member of AT MOST ONE role: the shared NOLOGIN runtime group of its own
 -- purpose (bam_rt_<purpose>). That group must be inert in every other respect: no LOGIN, no
 -- elevated attribute, not itself a member of anything, owning nothing, and the membership must
 -- INHERIT its privileges without allowing SET ROLE (session_user = current_user always).
 -- Everything here is an index probe: pg_auth_members is keyed by member/role and ownership is read
 -- from pg_shdepend (indexed by role), never by scanning pg_class/pg_proc/pg_namespace.
 SELECT (SELECT count(*) FROM pg_catalog.pg_auth_members WHERE member=p_role) <= 1
  AND NOT EXISTS(
   SELECT 1 FROM pg_catalog.pg_auth_members m JOIN pg_catalog.pg_roles g ON g.oid=m.roleid
   WHERE m.member=p_role AND (
        g.rolname <> 'bam_rt_' || p_purpose
     OR g.rolcanlogin OR g.rolsuper OR g.rolbypassrls OR g.rolcreaterole
     OR g.rolcreatedb OR g.rolreplication
     OR NOT m.inherit_option OR m.set_option
     OR EXISTS(SELECT 1 FROM pg_catalog.pg_auth_members gm WHERE gm.member=g.oid)
     OR EXISTS(SELECT 1 FROM pg_catalog.pg_shdepend d
               WHERE d.refclassid='pg_catalog.pg_authid'::pg_catalog.regclass
                 AND d.refobjid=g.oid AND d.deptype='o')))
$$;

CREATE FUNCTION bam_guard.tenant_binding()
RETURNS TABLE(tenant_id uuid,credential_generation bigint,purpose text)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE binding_row bam_guard.principal_bindings%ROWTYPE;
 started_at pg_catalog.timestamptz := clock_timestamp();
 checked_at pg_catalog.timestamptz;
BEGIN
 -- Acquire the credential guard FIRST. A WHERE expiry test before a row-lock wait
 -- can be stale when a competing retire rolls back and the original row survives.
 -- One indexed probe (UNIQUE role_name), O(1) in the number of principals.
 SELECT b.* INTO binding_row
 FROM bam_guard.principal_bindings b
 WHERE b.role_name=session_user::pg_catalog.text FOR SHARE OF b;
 IF NOT FOUND THEN RETURN; END IF;
 -- VOLATILE SPI query after the wait: do not reuse an earlier snapshot.
 IF NOT EXISTS(SELECT 1 FROM pg_catalog.pg_roles r
  WHERE r.oid=binding_row.role_oid AND r.rolname=binding_row.role_name
  AND r.rolname=session_user AND r.rolcanlogin
  AND NOT r.rolsuper AND NOT r.rolbypassrls AND NOT r.rolcreaterole
  AND NOT r.rolcreatedb AND NOT r.rolreplication
  AND bam_guard.runtime_membership_ok(r.oid,binding_row.purpose)
  AND NOT EXISTS(SELECT 1 FROM pg_catalog.pg_shdepend d
                 WHERE d.refclassid='pg_catalog.pg_authid'::pg_catalog.regclass
                   AND d.refobjid=r.oid AND d.deptype='o')) THEN
  RETURN;
 END IF;
 checked_at := clock_timestamp();
 IF checked_at < started_at OR checked_at < binding_row.created_at
  OR binding_row.state <> 'ACTIVE' OR checked_at >= binding_row.valid_until THEN
  RETURN;
 END IF;
 RETURN QUERY SELECT binding_row.tenant_id,binding_row.credential_generation,binding_row.purpose;
END $$;

CREATE FUNCTION bam_guard.register_principal(
 p_role text,p_oid oid,p_tenant uuid,p_generation bigint,p_purpose text,
 p_until timestamptz,p_operation uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r record; prior bam_guard.principal_bindings%ROWTYPE;
BEGIN
 IF p_role IS NULL OR p_role !~ '^[a-z][a-z0-9_]{0,62}$' THEN
  RAISE EXCEPTION 'invalid principal name' USING ERRCODE='23514';
 END IF;
 SELECT * INTO r FROM pg_catalog.pg_roles WHERE rolname=p_role AND oid=p_oid;
 IF NOT FOUND OR NOT r.rolcanlogin OR r.rolsuper OR r.rolbypassrls OR r.rolcreaterole
  OR r.rolcreatedb OR r.rolreplication
  OR NOT bam_guard.runtime_membership_ok(p_oid,p_purpose)
  OR EXISTS(SELECT 1 FROM pg_catalog.pg_shdepend d
            WHERE d.refclassid='pg_catalog.pg_authid'::pg_catalog.regclass
              AND d.refobjid=p_oid AND d.deptype='o') THEN
  RAISE EXCEPTION 'unsafe or mismatched principal' USING ERRCODE='23514';
 END IF;
 SELECT * INTO prior FROM bam_guard.principal_bindings WHERE role_oid=p_oid FOR UPDATE;
 IF FOUND THEN
  IF ROW(prior.role_name,prior.tenant_id,prior.credential_generation,prior.purpose,
         prior.valid_until,prior.last_operation_id,prior.state)
      IS NOT DISTINCT FROM ROW(p_role,p_tenant,p_generation,p_purpose,p_until,
                              p_operation,'ACTIVE'::text) THEN RETURN; END IF;
  RAISE EXCEPTION 'principal identity already reserved' USING ERRCODE='23505';
 END IF;
 INSERT INTO bam_guard.principal_bindings
  (role_oid,role_name,tenant_id,credential_generation,purpose,state,valid_until,last_operation_id)
 VALUES(p_oid,p_role,p_tenant,p_generation,p_purpose,'ACTIVE',p_until,p_operation);
END $$;

CREATE FUNCTION bam_guard.retire_principal(p_oid oid,p_operation uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE prior bam_guard.principal_bindings%ROWTYPE;
BEGIN
 SELECT * INTO prior FROM bam_guard.principal_bindings WHERE role_oid=p_oid FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'unknown principal' USING ERRCODE='23514'; END IF;
 IF prior.state='RETIRED' AND prior.last_operation_id=p_operation THEN RETURN; END IF;
 IF prior.state <> 'ACTIVE' THEN
  RAISE EXCEPTION 'principal retirement conflict' USING ERRCODE='23505';
 END IF;
 UPDATE bam_guard.principal_bindings
 SET state='RETIRED',retired_at=clock_timestamp(),last_operation_id=p_operation
 WHERE role_oid=p_oid;
END $$;
ALTER FUNCTION bam_guard.reject_evidence_change() OWNER TO bam_guard_owner;
ALTER FUNCTION bam_guard.binding_transition() OWNER TO bam_guard_owner;
ALTER FUNCTION bam_guard.tenant_binding() OWNER TO bam_guard_owner;
ALTER FUNCTION bam_guard.runtime_membership_ok(oid,text) OWNER TO bam_guard_owner;
ALTER FUNCTION bam_guard.register_principal(text,oid,uuid,bigint,text,timestamptz,uuid)
 OWNER TO bam_guard_owner;
ALTER FUNCTION bam_guard.retire_principal(oid,uuid) OWNER TO bam_guard_owner;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA bam_guard FROM PUBLIC;
"""


def install_registry(connection: Connection) -> None:
    """Install once in caller-owned transaction; refuse an unsafe owner or existing schema."""
    connection.exec_driver_sql("SET LOCAL search_path=pg_catalog,pg_temp")
    row = connection.exec_driver_sql(
        "SELECT rolcanlogin,rolsuper,rolbypassrls,rolcreaterole,rolcreatedb,rolreplication,"
        "EXISTS(SELECT 1 FROM pg_catalog.pg_auth_members WHERE member=r.oid) AS membership "
        "FROM pg_catalog.pg_roles r WHERE rolname='bam_guard_owner'"
    ).first()
    if row is None or any(row):
        raise ValueError("pre-created unprivileged NOLOGIN guard owner required")
    if connection.exec_driver_sql(
        "SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname='bam_guard'"
    ).first():
        raise ValueError("existing guard schema requires exact upgrade review")
    owned = connection.exec_driver_sql(
        "SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_class WHERE relowner=r.oid) "
        "OR EXISTS(SELECT 1 FROM pg_catalog.pg_namespace WHERE nspowner=r.oid) "
        "OR EXISTS(SELECT 1 FROM pg_catalog.pg_proc WHERE proowner=r.oid) "
        "OR EXISTS(SELECT 1 FROM pg_catalog.pg_database WHERE datdba=r.oid) "
        "OR EXISTS(SELECT 1 FROM pg_catalog.pg_default_acl WHERE defaclrole=r.oid) "
        "FROM pg_catalog.pg_roles r WHERE rolname='bam_guard_owner'"
    ).scalar_one()
    if owned:
        raise ValueError("guard owner must not own unrelated objects or pre-existing default ACLs")
    connection.exec_driver_sql(INSTALL_SQL, execution_options={"no_parameters": True})
