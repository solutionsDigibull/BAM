# ruff: noqa: E501
"""Platform ADMIN-WRITE authority (reusable pattern): reviewed `bam_platform` routines through which a super-admin
(platform operator, no tenant) changes PLATFORM data. Owner `bam_platform_owner`, SECURITY DEFINER, fixed search_path,
PUBLIC revoked, no dynamic SQL, bounded typed arguments, EXECUTE for the OPERATOR-SESSION LOGIN only (never a tenant
principal, never the legacy runtime role).

Every admin-write routine follows the same four steps, all inside the definer and ONE transaction:
 1. `operator_authorize_v1` (internal, executable by nobody else): the caller's operator authority is verified NOW
    (issuer ACTIVE, identity ACTIVE, principal ACTIVE, operator grant ACTIVE, family ACTIVE, operator session not
    revoked, captured epoch and generation current). Read-only; a refusal raises 22023 and writes nothing.
 2. the request key is looked up in `platform_operations`: a retry answers the recorded result, a reused key with a
    different intent is refused.
 3. the data is written (bounded, validated shape).
 4. ONE platform-level audit row and ONE `platform_operations` journal row, same transaction.

- `filetype_import_v1`  appends new versions of the platform Filetype rows (E3.13, ADR 0020): one `FILETYPE_VERSION_IMPORTED`
                        audit with the before/after rows and the workbook hash.
Adding a platform admin writer = one more routine that calls `operator_authorize_v1` and ends in `_journal`'s two inserts.
"""

from sbam_api.db.platform_sql import OWNER

FILETYPE_IMPORT = "bam_platform.filetype_import_v1(text,text,text,text,text,text,jsonb,jsonb,jsonb)"
FILETYPE_CURRENT = "bam_platform.filetype_current_v1(text,text,text)"
FILETYPE_QUARANTINE = "bam_platform.filetype_quarantine_v1(text,text,text,text,text,text)"
SMTP_HEALTH = "bam_platform.smtp_health_v1(text,text,text)"
ADMIN_WRITE_SIGNATURES = (FILETYPE_IMPORT, FILETYPE_CURRENT, FILETYPE_QUARANTINE, SMTP_HEALTH)
INTERNAL = ("bam_platform.operator_authorize_v1(text,text,text)",)

ROUTINES_SQL = r"""
CREATE FUNCTION bam_platform.operator_authorize_v1(p_issuer text, p_subject text, p_sid text)
RETURNS uuid LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE iss uuid; pid uuid; pr sbam.global_principals%ROWTYPE; fam sbam.global_session_families%ROWTYPE; os sbam.operator_sessions%ROWTYPE;
BEGIN
 IF p_issuer IS NULL OR length(p_issuer) NOT BETWEEN 1 AND 2048 OR p_subject IS NULL OR length(p_subject) NOT BETWEEN 1 AND 255
  OR p_sid IS NULL OR length(p_sid) NOT BETWEEN 1 AND 255 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 SELECT issuer_id INTO iss FROM sbam.identity_issuers WHERE issuer_uri=p_issuer AND lifecycle='ACTIVE';
 SELECT x.principal_id INTO pid FROM sbam.principal_identities x WHERE x.issuer_id=iss AND x.subject=p_subject AND x.binding_state='ACTIVE';
 IF iss IS NULL OR pid IS NULL THEN RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023'; END IF;
 SELECT g.* INTO pr FROM sbam.global_principals g WHERE g.principal_id=pid;
 IF pr.account_state <> 'ACTIVE' OR NOT EXISTS(SELECT 1 FROM sbam.operator_grants WHERE principal_id=pid AND state='ACTIVE') THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 SELECT f.* INTO fam FROM sbam.global_session_families f WHERE f.issuer_id=iss AND f.keycloak_sid=p_sid;
 IF NOT FOUND OR fam.principal_id <> pid OR fam.state <> 'ACTIVE' THEN RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023'; END IF;
 SELECT s.* INTO os FROM sbam.operator_sessions s WHERE s.family_id=fam.family_id;
 IF NOT FOUND OR os.revoked OR os.principal_epoch <> pr.principal_security_epoch OR os.family_generation <> fam.family_generation THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 RETURN pid;
END $$;

CREATE FUNCTION bam_platform.filetype_import_v1(p_issuer text, p_subject text, p_sid text, p_key text, p_sha256 text,
 p_label text, p_rows jsonb, p_before jsonb, p_warnings jsonb)
RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE pid uuid; fp text; prior sbam.platform_operations%ROWTYPE; aud uuid; n integer := 0; r jsonb; lbl text; ver integer;
 nowts timestamptz := clock_timestamp(); labels jsonb := '[]'::jsonb; rows_out jsonb := '{}'::jsonb;
BEGIN
 IF p_key IS NULL OR length(p_key) NOT BETWEEN 8 AND 128 OR p_sha256 IS NULL OR length(p_sha256) NOT BETWEEN 1 AND 71
  OR (p_label IS NOT NULL AND length(p_label) > 100)
  OR p_rows IS NULL OR jsonb_typeof(p_rows) <> 'array' OR jsonb_array_length(p_rows) NOT BETWEEN 1 AND 43
  OR p_before IS NULL OR jsonb_typeof(p_before) <> 'object' OR p_warnings IS NULL OR jsonb_typeof(p_warnings) <> 'array' THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 -- 1. authorization FIRST: nothing below runs for a caller that is not a current, admitted operator
 pid := bam_platform.operator_authorize_v1(p_issuer, p_subject, p_sid);
 -- 2. idempotency: the same key + intent answers the recorded result; another intent under the same key is refused
 fp := encode(sha256(convert_to('FILETYPE_IMPORT:'||p_sha256||':'||coalesce(p_label,'')||':'||p_rows::text,'UTF8')),'hex');
 PERFORM pg_advisory_xact_lock(hashtextextended('bam_platform:filetype_import',0));
 SELECT o.* INTO prior FROM sbam.platform_operations o WHERE o.principal_id=pid AND o.operation_kind='FILETYPE_IMPORT' AND o.request_key=p_key;
 IF FOUND THEN
  IF prior.intent_fingerprint <> fp THEN RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023'; END IF;
  RETURN (prior.result->>'rows')::integer;
 END IF;
 -- 3. the data: append one new version per changed row (the shipped row is version 1, the first import is 2)
 FOR r IN SELECT * FROM jsonb_array_elements(p_rows) LOOP
  IF jsonb_typeof(r) <> 'object' OR jsonb_typeof(r->'payload') <> 'object' OR (r->>'row_label') !~ '^Filetype #([1-9]|[1-3][0-9]|4[0-3])$' THEN
   RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
  END IF;
  lbl := r->>'row_label';
  SELECT coalesce(max(v.version),1)+1 INTO ver FROM sbam.filetype_row_versions v WHERE v.row_label=lbl;
  INSERT INTO sbam.filetype_row_versions(id,row_label,version,payload,workbook_sha256,version_label,created_at,created_by)
   VALUES(gen_random_uuid(),lbl,ver,r->'payload',p_sha256,p_label,nowts,p_subject);
  labels := labels || to_jsonb(lbl);
  rows_out := rows_out || jsonb_build_object(lbl, r->'payload');
  n := n + 1;
 END LOOP;
 -- 4. ONE platform audit and ONE journal row, same transaction
 aud := gen_random_uuid();
 INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id,before,after,at)
  VALUES(aud,'operator:'||p_subject,'FILETYPE_VERSION_IMPORTED','filetypes',p_sha256,'platform-admin',p_before,
         jsonb_build_object('workbook_sha256',p_sha256,'version_label',p_label,'changed',labels,'rows',rows_out,'warnings',p_warnings),nowts);
 INSERT INTO sbam.platform_operations(operation_id,principal_id,operation_kind,request_key,intent_fingerprint,result,audit_id,created_at)
  VALUES(gen_random_uuid(),pid,'FILETYPE_IMPORT',p_key,fp,jsonb_build_object('rows',n),aud,nowts);
 RETURN n;
END $$;

CREATE FUNCTION bam_platform.filetype_current_v1(p_issuer text, p_subject text, p_sid text)
RETURNS TABLE(row_label text, version integer, payload jsonb)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 -- read-only, but still operator-only: the caller's operator authority is verified NOW, inside SQL (SF-F4)
 PERFORM bam_platform.operator_authorize_v1(p_issuer, p_subject, p_sid);
 RETURN QUERY
  SELECT v.row_label::text, v.version, v.payload FROM sbam.filetype_row_versions v
   WHERE v.version = (SELECT max(x.version) FROM sbam.filetype_row_versions x WHERE x.row_label = v.row_label)
   ORDER BY v.row_label;
END $$;

CREATE FUNCTION bam_platform.filetype_quarantine_v1(p_issuer text, p_subject text, p_sid text, p_sha256 text,
 p_signature text, p_quarantine_key text)
RETURNS uuid LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE aud uuid := gen_random_uuid();
BEGIN
 IF p_sha256 IS NULL OR length(p_sha256) NOT BETWEEN 1 AND 71 OR p_signature IS NULL OR length(p_signature) NOT BETWEEN 1 AND 200
  OR p_quarantine_key IS NULL OR length(p_quarantine_key) NOT BETWEEN 1 AND 500 THEN
  RAISE EXCEPTION 'platform operation refused' USING ERRCODE='22023';
 END IF;
 PERFORM bam_platform.operator_authorize_v1(p_issuer, p_subject, p_sid);  -- authorization first
 -- The evidence of an infected PLATFORM workbook (the object itself sits under the platform storage scope): ONE platform-level
 -- audit row, no tenant (the explicit platform branch of audit_log), ids and the signature name only, never content.
 INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id,after,at)
  VALUES(aud,'operator:'||p_subject,'FILETYPE_IMPORT_REJECTED','filetypes',p_sha256,'platform-admin',
         jsonb_build_object('sha256',p_sha256,'signature',p_signature,'reason','MALWARE','quarantine_key',p_quarantine_key),clock_timestamp());
 RETURN aud;
END $$;

CREATE FUNCTION bam_platform.smtp_health_v1(p_issuer text, p_subject text, p_sid text)
RETURNS TABLE(ok boolean, at timestamptz, error_class text)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r record;
BEGIN
 -- operator authority is verified NOW, inside SQL (SMTP health is a platform surface)
 PERFORM bam_platform.operator_authorize_v1(p_issuer, p_subject, p_sid);
 -- The newest finished delivery attempt across tenants. Returns ONLY: outcome, time, and an ALLOWLISTED class. No tenant,
 -- recipient, subject, body or raw error text ever leaves: `last_error` is read here and reduced to `<kind>:<reason>` where both
 -- parts are short lowercase tokens, else the fixed word `other`. A last-send outcome is not proof of current connectivity.
 SELECT o.state, coalesce(o.sent_at,o.updated_at) AS t, o.last_error INTO r
  FROM sbam.email_outbox o WHERE o.state IN ('SENT','DEAD') ORDER BY o.updated_at DESC LIMIT 1;
 IF NOT FOUND THEN RETURN; END IF;  -- no trustworthy observation: no row (unknown)
 ok := r.state='SENT'; at := r.t;
 error_class := CASE WHEN r.state='SENT' THEN NULL
   WHEN r.last_error ~ '^(permanent|transient):[a-z_]{1,24}(:[0-9]{3})?$' THEN split_part(r.last_error,':',1)||':'||split_part(r.last_error,':',2)
   ELSE 'other' END;
 RETURN NEXT;
END $$;
"""

_ALL = (*ADMIN_WRITE_SIGNATURES, *INTERNAL)
_OWNERSHIP = tuple(f"ALTER FUNCTION {s} OWNER TO {OWNER}" for s in _ALL) + tuple(
    f"REVOKE ALL ON FUNCTION {s} FROM PUBLIC" for s in _ALL
)


def admin_ddl() -> tuple[str, ...]:
    """Run after `platform_ddl()` and `operator_ddl()` (the owner already has the identity and operator tables)."""
    return (
        f"GRANT SELECT, INSERT ON sbam.filetype_row_versions, sbam.platform_operations TO {OWNER}",
        f"GRANT SELECT (state, sent_at, updated_at, last_error) ON sbam.email_outbox TO {OWNER}",
        ROUTINES_SQL,
        *_OWNERSHIP,
    )


def admin_grants(login: str) -> tuple[str, ...]:
    """EXECUTE on the admin-write routines (never the internal helper) for the operator-session LOGIN."""
    return (
        f"GRANT USAGE ON SCHEMA bam_platform TO {login}",
        *(f"GRANT EXECUTE ON FUNCTION {s} TO {login}" for s in ADMIN_WRITE_SIGNATURES),
    )
