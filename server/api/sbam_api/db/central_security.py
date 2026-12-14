"""Fixed-schema central identity trigger DDL for the coordinated migration.

Not installed by imports or runtime. Role owners, RLS and protected command grants belong
to the separately reviewed integration. These invoker triggers constrain state changes;
they do not verify a human, grant eligibility, serialize business writes, or fence restores.
"""

SECURITY_SQLSTATE = "SBSEC"
CENTRAL_TABLES = (
    "identity_issuers",
    "global_principals",
    "principal_identities",
    "tenant_principal_bindings",
    "global_session_families",
    "global_security_operations",
)


def central_security_ddl() -> tuple[str, ...]:
    """Return DDL with no caller-controlled identifiers, payloads, schema or role names."""
    function = f"""
CREATE FUNCTION sbam.guard_central_security() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog AS $$
DECLARE
    changed boolean := false;
BEGIN
    IF TG_OP IN ('DELETE', 'TRUNCATE') THEN
        RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
    END IF;
    IF NEW.created_at IS DISTINCT FROM OLD.created_at
       OR NEW.row_version <> OLD.row_version + 1
       OR NEW.updated_at < OLD.updated_at THEN
        RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
    END IF;

    IF TG_TABLE_NAME = 'identity_issuers' THEN
        IF NEW.issuer_id IS DISTINCT FROM OLD.issuer_id
           OR NEW.issuer_uri IS DISTINCT FROM OLD.issuer_uri
           OR NEW.config_version < OLD.config_version
           OR NEW.config_version > OLD.config_version + 1
           OR (OLD.lifecycle = 'RETIRED' AND NEW.lifecycle <> 'RETIRED')
           OR (OLD.lifecycle = 'ACTIVE' AND NEW.lifecycle = 'PENDING')
           OR (OLD.retired_at IS NOT NULL AND NEW.retired_at IS DISTINCT FROM OLD.retired_at) THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
        END IF;
        changed := NEW.lifecycle IS DISTINCT FROM OLD.lifecycle
                   OR NEW.client_policy_ref IS DISTINCT FROM OLD.client_policy_ref
                   OR NEW.config_version IS DISTINCT FROM OLD.config_version;
        IF changed AND (NEW.config_version <> OLD.config_version + 1
                        OR NEW.audit_id IS NULL
                        OR NEW.audit_id IS NOT DISTINCT FROM OLD.audit_id) THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
        END IF;
        IF OLD.lifecycle = 'RETIRED' AND changed THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
        END IF;
    ELSIF TG_TABLE_NAME = 'global_principals' THEN
        IF NEW.principal_id IS DISTINCT FROM OLD.principal_id
           OR NEW.principal_security_epoch < OLD.principal_security_epoch
           OR NEW.principal_security_epoch > OLD.principal_security_epoch + 1
           OR (OLD.account_state = 'CLOSED' AND NEW.account_state <> 'CLOSED')
           OR (OLD.account_state <> 'PENDING' AND NEW.account_state = 'PENDING') THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
        END IF;
        changed := NEW.account_state IS DISTINCT FROM OLD.account_state
                   OR NEW.principal_security_epoch IS DISTINCT FROM OLD.principal_security_epoch;
        IF changed AND (NEW.principal_security_epoch <> OLD.principal_security_epoch + 1
                        OR NEW.audit_id IS NULL
                        OR NEW.audit_id IS NOT DISTINCT FROM OLD.audit_id) THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
        END IF;
    ELSIF TG_TABLE_NAME = 'principal_identities' THEN
        IF NEW.issuer_id IS DISTINCT FROM OLD.issuer_id
           OR NEW.subject IS DISTINCT FROM OLD.subject
           OR NEW.principal_id IS DISTINCT FROM OLD.principal_id
           OR (OLD.binding_state = 'RETIRED' AND NEW.binding_state <> 'RETIRED')
           OR (OLD.binding_state <> 'PENDING' AND NEW.binding_state = 'PENDING')
           OR (OLD.binding_state <> 'PENDING' AND
               (NEW.verified_at IS DISTINCT FROM OLD.verified_at
                OR NEW.evidence_ref IS DISTINCT FROM OLD.evidence_ref))
           OR (OLD.retired_at IS NOT NULL AND NEW.retired_at IS DISTINCT FROM OLD.retired_at) THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
        END IF;
        changed := NEW.binding_state IS DISTINCT FROM OLD.binding_state;
    ELSIF TG_TABLE_NAME = 'tenant_principal_bindings' THEN
        IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
           OR NEW.user_id IS DISTINCT FROM OLD.user_id
           OR NEW.principal_id IS DISTINCT FROM OLD.principal_id
           OR NEW.binding_revision < OLD.binding_revision
           OR NEW.binding_revision > OLD.binding_revision + 1
           OR (OLD.binding_state = 'RETIRED' AND NEW.binding_state <> 'RETIRED')
           OR (OLD.binding_state <> 'PENDING' AND NEW.binding_state = 'PENDING')
           OR (OLD.binding_state <> 'PENDING'
               AND NEW.evidence_ref IS DISTINCT FROM OLD.evidence_ref)
           OR (OLD.retired_at IS NOT NULL AND NEW.retired_at IS DISTINCT FROM OLD.retired_at) THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
        END IF;
        changed := NEW.binding_state IS DISTINCT FROM OLD.binding_state
                   OR NEW.binding_revision IS DISTINCT FROM OLD.binding_revision;
        IF changed AND NEW.binding_revision <> OLD.binding_revision + 1 THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
        END IF;
    ELSIF TG_TABLE_NAME = 'global_session_families' THEN
        IF NEW.family_id IS DISTINCT FROM OLD.family_id
           OR NEW.issuer_id IS DISTINCT FROM OLD.issuer_id
           OR NEW.subject IS DISTINCT FROM OLD.subject
           OR NEW.principal_id IS DISTINCT FROM OLD.principal_id
           OR NEW.keycloak_sid IS DISTINCT FROM OLD.keycloak_sid
           OR NEW.first_observed_at IS DISTINCT FROM OLD.first_observed_at
           OR NEW.retain_until < OLD.retain_until
           OR (OLD.state = 'REVOKED' AND
               (NEW.state <> 'REVOKED' OR NEW.revoked_at IS DISTINCT FROM OLD.revoked_at)) THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
        END IF;
        changed := NEW.state IS DISTINCT FROM OLD.state;
        IF (changed AND NEW.family_generation <> OLD.family_generation + 1)
           OR (NOT changed AND NEW.family_generation <> OLD.family_generation) THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
        END IF;
    ELSIF TG_TABLE_NAME = 'global_security_operations' THEN
        IF NEW.operation_id IS DISTINCT FROM OLD.operation_id
           OR NEW.principal_id IS DISTINCT FROM OLD.principal_id
           OR NEW.family_id IS DISTINCT FROM OLD.family_id
           OR NEW.operation_kind IS DISTINCT FROM OLD.operation_kind
           OR NEW.request_key IS DISTINCT FROM OLD.request_key
           OR NEW.intent_fingerprint IS DISTINCT FROM OLD.intent_fingerprint
           OR NEW.retain_until < OLD.retain_until
           OR (OLD.state <> 'PENDING' AND
               (NEW.state IS DISTINCT FROM OLD.state
                OR NEW.result_fingerprint IS DISTINCT FROM OLD.result_fingerprint)) THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
        END IF;
        changed := NEW.state IS DISTINCT FROM OLD.state;
    ELSE
        RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
    END IF;

    IF (changed AND (NEW.audit_id IS NULL OR NEW.audit_id IS NOT DISTINCT FROM OLD.audit_id))
       OR (NOT changed AND NEW.audit_id IS DISTINCT FROM OLD.audit_id) THEN
        RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = '{SECURITY_SQLSTATE}';
    END IF;
    RETURN NEW;
END
$$
"""
    statements = [function, "REVOKE ALL ON FUNCTION sbam.guard_central_security() FROM PUBLIC"]
    for table in CENTRAL_TABLES:
        statements.extend(
            (
                f'CREATE TRIGGER "{table}_security_row" BEFORE UPDATE OR DELETE '
                f'ON sbam."{table}" FOR EACH ROW EXECUTE FUNCTION sbam.guard_central_security()',
                f'CREATE TRIGGER "{table}_security_truncate" BEFORE TRUNCATE '
                f'ON sbam."{table}" FOR EACH STATEMENT '
                "EXECUTE FUNCTION sbam.guard_central_security()",
            )
        )
    return tuple(statements)
