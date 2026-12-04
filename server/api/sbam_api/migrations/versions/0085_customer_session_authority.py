"""Add retained central identity and customer session authority; no enrollment or grants.

LOCAL coordinated revision, regenerate numbering against current upstream before publication.
No existing rows are transformed. Runtime authentication is not enabled by installing tables.
Downgrade is permitted only while ALL newly introduced authority tables are empty.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import sqlalchemy as sa
from alembic import op

revision: str = "0085_customer_session_authority"
down_revision: str | Sequence[str] | None = "0084_project_tenant_root"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "customer_security_epochs",
    "customer_session_operations",
    "global_principals",
    "identity_issuers",
    "principal_identities",
    "tenant_principal_bindings",
    "global_session_families",
    "customer_session_admissions",
    "global_security_operations",
    "customer_session_challenges",
    "customer_session_leases",
)

_SECURITY_DDL = (
    """
CREATE FUNCTION sbam.guard_central_security() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog AS $$
DECLARE
    changed boolean := false;
BEGIN
    IF TG_OP IN ('DELETE', 'TRUNCATE') THEN
        RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = 'SBSEC';
    END IF;
    IF NEW.created_at IS DISTINCT FROM OLD.created_at
       OR NEW.row_version <> OLD.row_version + 1
       OR NEW.updated_at < OLD.updated_at THEN
        RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = 'SBSEC';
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
            USING ERRCODE = 'SBSEC';
        END IF;
        changed := NEW.lifecycle IS DISTINCT FROM OLD.lifecycle
                   OR NEW.client_policy_ref IS DISTINCT FROM OLD.client_policy_ref
                   OR NEW.config_version IS DISTINCT FROM OLD.config_version;
        IF changed AND (NEW.config_version <> OLD.config_version + 1
                        OR NEW.audit_id IS NULL
                        OR NEW.audit_id IS NOT DISTINCT FROM OLD.audit_id) THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = 'SBSEC';
        END IF;
        IF OLD.lifecycle = 'RETIRED' AND changed THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = 'SBSEC';
        END IF;
    ELSIF TG_TABLE_NAME = 'global_principals' THEN
        IF NEW.principal_id IS DISTINCT FROM OLD.principal_id
           OR NEW.principal_security_epoch < OLD.principal_security_epoch
           OR NEW.principal_security_epoch > OLD.principal_security_epoch + 1
           OR (OLD.account_state = 'CLOSED' AND NEW.account_state <> 'CLOSED')
           OR (OLD.account_state <> 'PENDING' AND NEW.account_state = 'PENDING') THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = 'SBSEC';
        END IF;
        changed := NEW.account_state IS DISTINCT FROM OLD.account_state
                   OR NEW.principal_security_epoch IS DISTINCT FROM OLD.principal_security_epoch;
        IF changed AND (NEW.principal_security_epoch <> OLD.principal_security_epoch + 1
                        OR NEW.audit_id IS NULL
                        OR NEW.audit_id IS NOT DISTINCT FROM OLD.audit_id) THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = 'SBSEC';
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
            USING ERRCODE = 'SBSEC';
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
            USING ERRCODE = 'SBSEC';
        END IF;
        changed := NEW.binding_state IS DISTINCT FROM OLD.binding_state
                   OR NEW.binding_revision IS DISTINCT FROM OLD.binding_revision;
        IF changed AND NEW.binding_revision <> OLD.binding_revision + 1 THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = 'SBSEC';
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
            USING ERRCODE = 'SBSEC';
        END IF;
        changed := NEW.state IS DISTINCT FROM OLD.state;
        IF (changed AND NEW.family_generation <> OLD.family_generation + 1)
           OR (NOT changed AND NEW.family_generation <> OLD.family_generation) THEN
            RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = 'SBSEC';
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
            USING ERRCODE = 'SBSEC';
        END IF;
        changed := NEW.state IS DISTINCT FROM OLD.state;
    ELSE
        RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = 'SBSEC';
    END IF;

    IF (changed AND (NEW.audit_id IS NULL OR NEW.audit_id IS NOT DISTINCT FROM OLD.audit_id))
       OR (NOT changed AND NEW.audit_id IS DISTINCT FROM OLD.audit_id) THEN
        RAISE EXCEPTION 'security authority transition refused'
            USING ERRCODE = 'SBSEC';
    END IF;
    RETURN NEW;
END
$$
""",
    """
REVOKE ALL ON FUNCTION sbam.guard_central_security() FROM PUBLIC
""",
    """
CREATE TRIGGER "identity_issuers_security_row"
BEFORE UPDATE OR DELETE
ON sbam."identity_issuers"
FOR EACH ROW
EXECUTE FUNCTION sbam.guard_central_security()
""",
    """
CREATE TRIGGER "identity_issuers_security_truncate"
BEFORE TRUNCATE
ON sbam."identity_issuers"
FOR EACH STATEMENT
EXECUTE FUNCTION sbam.guard_central_security()
""",
    """
CREATE TRIGGER "global_principals_security_row"
BEFORE UPDATE OR DELETE
ON sbam."global_principals"
FOR EACH ROW
EXECUTE FUNCTION sbam.guard_central_security()
""",
    """
CREATE TRIGGER "global_principals_security_truncate"
BEFORE TRUNCATE
ON sbam."global_principals"
FOR EACH STATEMENT
EXECUTE FUNCTION sbam.guard_central_security()
""",
    """
CREATE TRIGGER "principal_identities_security_row"
BEFORE UPDATE OR DELETE
ON sbam."principal_identities"
FOR EACH ROW
EXECUTE FUNCTION sbam.guard_central_security()
""",
    """
CREATE TRIGGER "principal_identities_security_truncate"
BEFORE TRUNCATE
ON sbam."principal_identities"
FOR EACH STATEMENT
EXECUTE FUNCTION sbam.guard_central_security()
""",
    """
CREATE TRIGGER "tenant_principal_bindings_security_row"
BEFORE UPDATE OR DELETE
ON sbam."tenant_principal_bindings"
FOR EACH ROW
EXECUTE FUNCTION sbam.guard_central_security()
""",
    """
CREATE TRIGGER "tenant_principal_bindings_security_truncate"
BEFORE TRUNCATE
ON sbam."tenant_principal_bindings"
FOR EACH STATEMENT
EXECUTE FUNCTION sbam.guard_central_security()
""",
    """
CREATE TRIGGER "global_session_families_security_row"
BEFORE UPDATE OR DELETE
ON sbam."global_session_families"
FOR EACH ROW
EXECUTE FUNCTION sbam.guard_central_security()
""",
    """
CREATE TRIGGER "global_session_families_security_truncate"
BEFORE TRUNCATE
ON sbam."global_session_families"
FOR EACH STATEMENT
EXECUTE FUNCTION sbam.guard_central_security()
""",
    """
CREATE TRIGGER "global_security_operations_security_row"
BEFORE UPDATE OR DELETE
ON sbam."global_security_operations"
FOR EACH ROW
EXECUTE FUNCTION sbam.guard_central_security()
""",
    """
CREATE TRIGGER "global_security_operations_security_truncate"
BEFORE TRUNCATE
ON sbam."global_security_operations"
FOR EACH STATEMENT
EXECUTE FUNCTION sbam.guard_central_security()
""",
)


@contextmanager
def _window() -> Iterator[None]:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        raise RuntimeError("session authority migration requires PostgreSQL")
    with bind.begin_nested():
        prior = bind.execute(
            sa.text(
                "SELECT current_setting('lock_timeout'),current_setting('statement_timeout'),"
                "current_setting('search_path')"
            )
        ).one()
        bind.execute(sa.text("SET LOCAL search_path=pg_catalog,pg_temp"))
        bind.execute(sa.text("SET LOCAL lock_timeout='1s'"))
        bind.execute(sa.text("SET LOCAL statement_timeout='30s'"))
        bind.execute(
            sa.text(
                "LOCK TABLE sbam.tenants,sbam.users,sbam.audit_log "
                "IN SHARE ROW EXCLUSIVE MODE NOWAIT"
            )
        )
        if bind.scalar(
            sa.text(
                "SELECT row_security_active('sbam.tenants'::regclass) OR "
                "row_security_active('sbam.users'::regclass) OR "
                "row_security_active('sbam.audit_log'::regclass)"
            )
        ):
            raise RuntimeError("unfiltered maintenance scope required for session authority")
        yield
        bind.execute(
            sa.text(
                "SELECT set_config('lock_timeout',:lock,true),"
                "set_config('statement_timeout',:statement,true),set_config('searc"
                "h_path',:path,true)"
            ),
            {"lock": prior[0], "statement": prior[1], "path": prior[2]},
        )


def _legacy_runtime_role_exists(bind: sa.engine.Connection) -> bool:
    return bool(
        bind.scalar(sa.text("SELECT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='sbam_app')"))
    )


def upgrade() -> None:
    with _window():
        bind = op.get_bind()
        for name in TABLES:
            if (
                bind.scalar(sa.text("SELECT to_regclass(:name)"), {"name": "sbam." + name})
                is not None
            ):
                raise RuntimeError("existing session authority object requires explicit review")
        if bind.scalar(
            sa.text(
                "SELECT EXISTS(SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                "WHERE n.nspname='sbam' AND p.proname='guard_central_security')"
            )
        ):
            raise RuntimeError("existing session authority helper requires explicit review")
        # ### commands auto generated by Alembic - please adjust! ###
        op.create_table(
            "customer_security_epochs",
            sa.Column("actor_id", sa.Uuid(), nullable=False),
            sa.Column("security_epoch", sa.BigInteger(), nullable=False),
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("created_by", sa.String(length=255), nullable=True),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("row_version", sa.Integer(), nullable=False),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.CheckConstraint(
                "deleted_at IS NULL", name=op.f("ck_customer_security_epochs_retained")
            ),
            sa.CheckConstraint(
                "security_epoch >= 1", name=op.f("ck_customer_security_epochs_epoch_positive")
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "actor_id"],
                ["sbam.users.tenant_id", "sbam.users.id"],
                name=op.f("fk_customer_security_epochs_tenant_id_users"),
                ondelete="RESTRICT",
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_security_epochs")),
            sa.UniqueConstraint(
                "tenant_id", "actor_id", name=op.f("uq_customer_security_epochs_tenant_id_actor_id")
            ),
            schema="sbam",
        )
        op.create_index(
            op.f("ix_customer_security_epochs_tenant_id"),
            "customer_security_epochs",
            ["tenant_id"],
            unique=False,
            schema="sbam",
        )
        op.create_table(
            "customer_session_operations",
            sa.Column("actor_id", sa.Uuid(), nullable=False),
            sa.Column("operation_id", sa.String(length=255), nullable=False),
            sa.Column("fingerprint", sa.String(length=64), nullable=False),
            sa.Column("context_key", sa.String(length=64), nullable=False),
            sa.Column("result_outcome", sa.String(length=16), nullable=False),
            sa.Column("result_reason", sa.String(length=64), nullable=False),
            sa.Column("result_revision", sa.BigInteger(), nullable=True),
            sa.Column("result_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("result_idle_seconds", sa.Integer(), nullable=True),
            sa.Column("result_absolute_seconds", sa.Integer(), nullable=True),
            sa.Column("result_token_seconds", sa.Integer(), nullable=True),
            sa.Column("result_step_up_seconds", sa.Integer(), nullable=True),
            sa.Column("deny_until", sa.DateTime(timezone=True), nullable=False),
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("created_by", sa.String(length=255), nullable=True),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("row_version", sa.Integer(), nullable=False),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.CheckConstraint(
                "(result_outcome = 'allow' AND result_reason = 'allowed') OR "
                "(result_outcome = 'deny' AND result_reason != 'allowed')",
                name=op.f("ck_customer_session_operations_outcome_reason_pair"),
            ),
            sa.CheckConstraint(
                "result_outcome != 'allow' OR (result_expires_at IS NOT NULL AND "
                "result_revision IS NOT NULL AND result_idle_seconds IS NOT NULL)",
                name=op.f("ck_customer_session_operations_allow_result"),
            ),
            sa.CheckConstraint(
                "result_outcome IN ('allow','deny')",
                name=op.f("ck_customer_session_operations_committed_outcome"),
            ),
            sa.CheckConstraint(
                "result_reason IN ('absolute_expired', 'admission_revoked', "
                "'allowed', 'binding_changed', 'generation_superseded', "
                "'idle_expired', 'no_current_grant', 'recovery_changed', "
                "'revoked', 'unknown_session')",
                name=op.f("ck_customer_session_operations_result_reason_valid"),
            ),
            sa.CheckConstraint(
                "(result_idle_seconds IS NULL AND result_absolute_seconds IS NULL "
                "AND result_token_seconds IS NULL AND result_step_up_seconds IS "
                "NULL) OR (result_idle_seconds IS NOT NULL AND "
                "result_absolute_seconds IS NOT NULL AND result_token_seconds IS "
                "NOT NULL AND result_step_up_seconds IS NOT NULL AND "
                "result_idle_seconds > 0 AND result_idle_seconds <= "
                "result_absolute_seconds AND result_absolute_seconds <= 43200 AND "
                "result_token_seconds BETWEEN 120 AND 300 AND "
                "result_step_up_seconds BETWEEN 120 AND 300)",
                name=op.f("ck_customer_session_operations_result_caps"),
            ),
            sa.CheckConstraint(
                "deleted_at IS NULL", name=op.f("ck_customer_session_operations_retained")
            ),
            sa.CheckConstraint(
                "deny_until >= created_at AND (result_expires_at IS NULL OR "
                "deny_until >= result_expires_at)",
                name=op.f("ck_customer_session_operations_result_retention"),
            ),
            sa.CheckConstraint(
                "length(fingerprint) = 64",
                name=op.f("ck_customer_session_operations_fingerprint_length"),
            ),
            sa.CheckConstraint(
                "length(operation_id) > 0 AND length(context_key) > 0",
                name=op.f("ck_customer_session_operations_operation_present"),
            ),
            sa.CheckConstraint(
                "length(result_reason) > 0",
                name=op.f("ck_customer_session_operations_reason_present"),
            ),
            sa.CheckConstraint(
                "result_revision IS NULL OR result_revision >= 1",
                name=op.f("ck_customer_session_operations_result_revision"),
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "actor_id"],
                ["sbam.users.tenant_id", "sbam.users.id"],
                name=op.f("fk_customer_session_operations_tenant_id_users"),
                ondelete="RESTRICT",
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_session_operations")),
            sa.UniqueConstraint(
                "tenant_id",
                "actor_id",
                "operation_id",
                name=op.f("uq_customer_session_operations_tenant_id_actor_id_operation_id"),
            ),
            schema="sbam",
        )
        op.create_index(
            op.f("ix_customer_session_operations_tenant_id"),
            "customer_session_operations",
            ["tenant_id"],
            unique=False,
            schema="sbam",
        )
        op.create_table(
            "global_principals",
            sa.Column("principal_id", sa.Uuid(), nullable=False),
            sa.Column("account_state", sa.String(length=16), nullable=False),
            sa.Column("principal_security_epoch", sa.BigInteger(), nullable=False),
            sa.Column("audit_id", sa.Uuid(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("row_version", sa.Integer(), nullable=False),
            sa.CheckConstraint(
                "account_state = 'PENDING' OR audit_id IS NOT NULL",
                name=op.f("ck_global_principals_effective_state_audited"),
            ),
            sa.CheckConstraint(
                "account_state IN ('PENDING', 'ACTIVE', 'DISABLED', 'CLOSED')",
                name=op.f("ck_global_principals_account_state_valid"),
            ),
            sa.CheckConstraint(
                "principal_security_epoch >= 1",
                name=op.f("ck_global_principals_security_epoch_positive"),
            ),
            sa.ForeignKeyConstraint(
                ["audit_id"],
                ["sbam.audit_log.id"],
                name=op.f("fk_global_principals_audit_id_audit_log"),
                ondelete="RESTRICT",
                initially="DEFERRED",
                deferrable=True,
            ),
            sa.PrimaryKeyConstraint("principal_id", name=op.f("pk_global_principals")),
            schema="sbam",
        )
        op.create_index(
            "ix_global_principals_state",
            "global_principals",
            ["account_state", "principal_id"],
            unique=False,
            schema="sbam",
        )
        op.create_table(
            "identity_issuers",
            sa.Column("issuer_id", sa.Uuid(), nullable=False),
            sa.Column("issuer_uri", sa.String(length=2048), nullable=False),
            sa.Column("config_version", sa.BigInteger(), nullable=False),
            sa.Column("client_policy_ref", sa.String(length=255), nullable=False),
            sa.Column("lifecycle", sa.String(length=16), nullable=False),
            sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("audit_id", sa.Uuid(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("row_version", sa.Integer(), nullable=False),
            sa.CheckConstraint(
                "(lifecycle = 'RETIRED' AND retired_at IS NOT NULL) OR (lifecycle "
                "!= 'RETIRED' AND retired_at IS NULL)",
                name=op.f("ck_identity_issuers_retirement_pair"),
            ),
            sa.CheckConstraint(
                "lifecycle = 'PENDING' OR audit_id IS NOT NULL",
                name=op.f("ck_identity_issuers_published_audited"),
            ),
            sa.CheckConstraint(
                "lifecycle IN ('PENDING', 'ACTIVE', 'RETIRED')",
                name=op.f("ck_identity_issuers_lifecycle_valid"),
            ),
            sa.CheckConstraint(
                "config_version >= 1", name=op.f("ck_identity_issuers_config_version_positive")
            ),
            sa.CheckConstraint(
                "length(client_policy_ref) > 0",
                name=op.f("ck_identity_issuers_client_policy_present"),
            ),
            sa.CheckConstraint(
                "length(issuer_uri) BETWEEN 1 AND 2048 AND octet_length(issuer_uri) <= 2000",
                name=op.f("ck_identity_issuers_issuer_index_bound"),
            ),
            sa.ForeignKeyConstraint(
                ["audit_id"],
                ["sbam.audit_log.id"],
                name=op.f("fk_identity_issuers_audit_id_audit_log"),
                ondelete="RESTRICT",
                initially="DEFERRED",
                deferrable=True,
            ),
            sa.PrimaryKeyConstraint("issuer_id", name=op.f("pk_identity_issuers")),
            sa.UniqueConstraint(
                "issuer_id", "issuer_uri", name=op.f("uq_identity_issuers_issuer_id_issuer_uri")
            ),
            sa.UniqueConstraint("issuer_uri", name=op.f("uq_identity_issuers_issuer_uri")),
            schema="sbam",
        )
        op.create_index(
            "ix_identity_issuers_lifecycle",
            "identity_issuers",
            ["lifecycle", "issuer_id"],
            unique=False,
            schema="sbam",
        )
        op.create_table(
            "principal_identities",
            sa.Column("issuer_id", sa.Uuid(), nullable=False),
            sa.Column("subject", sa.String(length=255), nullable=False),
            sa.Column("principal_id", sa.Uuid(), nullable=False),
            sa.Column("binding_state", sa.String(length=16), nullable=False),
            sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("evidence_ref", sa.String(length=255), nullable=True),
            sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("audit_id", sa.Uuid(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("row_version", sa.Integer(), nullable=False),
            sa.CheckConstraint(
                "(binding_state = 'RETIRED' AND retired_at IS NOT NULL) OR "
                "(binding_state != 'RETIRED' AND retired_at IS NULL)",
                name=op.f("ck_principal_identities_retirement_pair"),
            ),
            sa.CheckConstraint(
                "binding_state = 'PENDING' OR (verified_at IS NOT NULL AND "
                "evidence_ref IS NOT NULL AND audit_id IS NOT NULL)",
                name=op.f("ck_principal_identities_verified_binding"),
            ),
            sa.CheckConstraint(
                "binding_state IN ('PENDING', 'ACTIVE', 'RETIRED')",
                name=op.f("ck_principal_identities_binding_state_valid"),
            ),
            sa.CheckConstraint(
                "evidence_ref IS NULL OR length(evidence_ref) > 0",
                name=op.f("ck_principal_identities_evidence_present"),
            ),
            sa.CheckConstraint(
                "length(subject) BETWEEN 1 AND 255 AND octet_length(subject) <= 512",
                name=op.f("ck_principal_identities_subject_index_bound"),
            ),
            sa.ForeignKeyConstraint(
                ["audit_id"],
                ["sbam.audit_log.id"],
                name=op.f("fk_principal_identities_audit_id_audit_log"),
                ondelete="RESTRICT",
                initially="DEFERRED",
                deferrable=True,
            ),
            sa.ForeignKeyConstraint(
                ["issuer_id"],
                ["sbam.identity_issuers.issuer_id"],
                name=op.f("fk_principal_identities_issuer_id_identity_issuers"),
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["principal_id"],
                ["sbam.global_principals.principal_id"],
                name=op.f("fk_principal_identities_principal_id_global_principals"),
                ondelete="RESTRICT",
            ),
            sa.PrimaryKeyConstraint("issuer_id", "subject", name=op.f("pk_principal_identities")),
            sa.UniqueConstraint(
                "issuer_id",
                "subject",
                "principal_id",
                name=op.f("uq_principal_identities_issuer_id_subject_principal_id"),
            ),
            schema="sbam",
        )
        op.create_index(
            "ix_principal_identities_principal",
            "principal_identities",
            ["principal_id", "issuer_id"],
            unique=False,
            schema="sbam",
        )
        op.create_table(
            "tenant_principal_bindings",
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column("user_id", sa.Uuid(), nullable=False),
            sa.Column("principal_id", sa.Uuid(), nullable=False),
            sa.Column("binding_state", sa.String(length=16), nullable=False),
            sa.Column("binding_revision", sa.BigInteger(), nullable=False),
            sa.Column("evidence_ref", sa.String(length=255), nullable=True),
            sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("audit_id", sa.Uuid(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("row_version", sa.Integer(), nullable=False),
            sa.CheckConstraint(
                "(binding_state = 'RETIRED' AND retired_at IS NOT NULL) OR "
                "(binding_state != 'RETIRED' AND retired_at IS NULL)",
                name=op.f("ck_tenant_principal_bindings_retirement_pair"),
            ),
            sa.CheckConstraint(
                "binding_state = 'PENDING' OR (audit_id IS NOT NULL AND evidence_ref IS NOT NULL)",
                name=op.f("ck_tenant_principal_bindings_verified_binding"),
            ),
            sa.CheckConstraint(
                "binding_state IN ('PENDING', 'ACTIVE', 'RETIRED')",
                name=op.f("ck_tenant_principal_bindings_binding_state_valid"),
            ),
            sa.CheckConstraint(
                "binding_revision >= 1",
                name=op.f("ck_tenant_principal_bindings_binding_revision_positive"),
            ),
            sa.CheckConstraint(
                "evidence_ref IS NULL OR length(evidence_ref) > 0",
                name=op.f("ck_tenant_principal_bindings_evidence_present"),
            ),
            sa.ForeignKeyConstraint(
                ["audit_id"],
                ["sbam.audit_log.id"],
                name=op.f("fk_tenant_principal_bindings_audit_id_audit_log"),
                ondelete="RESTRICT",
                initially="DEFERRED",
                deferrable=True,
            ),
            sa.ForeignKeyConstraint(
                ["principal_id"],
                ["sbam.global_principals.principal_id"],
                name=op.f("fk_tenant_principal_bindings_principal_id_global_principals"),
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "user_id"],
                ["sbam.users.tenant_id", "sbam.users.id"],
                name=op.f("fk_tenant_principal_bindings_tenant_id_users"),
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id"],
                ["sbam.tenants.id"],
                name=op.f("fk_tenant_principal_bindings_tenant_id_tenants"),
                ondelete="RESTRICT",
            ),
            sa.PrimaryKeyConstraint(
                "tenant_id", "user_id", name=op.f("pk_tenant_principal_bindings")
            ),
            sa.UniqueConstraint(
                "tenant_id",
                "user_id",
                "principal_id",
                name=op.f("uq_tenant_principal_bindings_tenant_id_user_id_principal_id"),
            ),
            schema="sbam",
        )
        op.create_index(
            "ix_tenant_principal_bindings_principal",
            "tenant_principal_bindings",
            ["principal_id", "tenant_id", "user_id"],
            unique=False,
            schema="sbam",
        )
        op.create_table(
            "global_session_families",
            sa.Column("family_id", sa.Uuid(), nullable=False),
            sa.Column("issuer_id", sa.Uuid(), nullable=False),
            sa.Column("subject", sa.String(length=255), nullable=False),
            sa.Column("principal_id", sa.Uuid(), nullable=False),
            sa.Column("keycloak_sid", sa.String(length=255), nullable=False),
            sa.Column("family_generation", sa.BigInteger(), nullable=False),
            sa.Column("state", sa.String(length=16), nullable=False),
            sa.Column("first_observed_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("retain_until", sa.DateTime(timezone=True), nullable=False),
            sa.Column("audit_id", sa.Uuid(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("row_version", sa.Integer(), nullable=False),
            sa.CheckConstraint(
                "(state = 'REVOKED' AND revoked_at IS NOT NULL) OR (state = "
                "'ACTIVE' AND revoked_at IS NULL)",
                name=op.f("ck_global_session_families_revocation_pair"),
            ),
            sa.CheckConstraint(
                "state IN ('ACTIVE', 'REVOKED')",
                name=op.f("ck_global_session_families_state_valid"),
            ),
            sa.CheckConstraint(
                "family_generation >= 1",
                name=op.f("ck_global_session_families_family_generation_positive"),
            ),
            sa.CheckConstraint(
                "length(keycloak_sid) BETWEEN 1 AND 255 AND octet_length(keycloak_sid) <= 512",
                name=op.f("ck_global_session_families_session_index_bound"),
            ),
            sa.CheckConstraint(
                "retain_until >= first_observed_at AND (revoked_at IS NULL OR "
                "(revoked_at >= first_observed_at AND revoked_at <= retain_until))",
                name=op.f("ck_global_session_families_retention_window"),
            ),
            sa.ForeignKeyConstraint(
                ["audit_id"],
                ["sbam.audit_log.id"],
                name=op.f("fk_global_session_families_audit_id_audit_log"),
                ondelete="RESTRICT",
                initially="DEFERRED",
                deferrable=True,
            ),
            sa.ForeignKeyConstraint(
                ["issuer_id", "subject", "principal_id"],
                [
                    "sbam.principal_identities.issuer_id",
                    "sbam.principal_identities.subject",
                    "sbam.principal_identities.principal_id",
                ],
                name=op.f("fk_global_session_families_issuer_id_principal_identities"),
                ondelete="RESTRICT",
            ),
            sa.PrimaryKeyConstraint("family_id", name=op.f("pk_global_session_families")),
            sa.UniqueConstraint(
                "family_id",
                "principal_id",
                "issuer_id",
                "subject",
                "keycloak_sid",
                name=op.f(
                    "uq_global_session_families_family_id_principal_id_issuer_id_subje"
                    "ct_keycloak_sid"
                ),
            ),
            sa.UniqueConstraint(
                "family_id",
                "principal_id",
                name=op.f("uq_global_session_families_family_id_principal_id"),
            ),
            sa.UniqueConstraint(
                "issuer_id",
                "keycloak_sid",
                name=op.f("uq_global_session_families_issuer_id_keycloak_sid"),
            ),
            schema="sbam",
        )
        op.create_index(
            "ix_global_session_families_principal",
            "global_session_families",
            ["principal_id", "state", "family_id"],
            unique=False,
            schema="sbam",
        )
        op.create_index(
            "ix_global_session_families_retention",
            "global_session_families",
            ["retain_until"],
            unique=False,
            schema="sbam",
        )
        op.create_table(
            "customer_session_admissions",
            sa.Column("actor_id", sa.Uuid(), nullable=False),
            sa.Column("principal_id", sa.Uuid(), nullable=False),
            sa.Column("issuer_id", sa.Uuid(), nullable=False),
            sa.Column("family_id", sa.Uuid(), nullable=False),
            sa.Column("principal_security_epoch", sa.BigInteger(), nullable=False),
            sa.Column("family_generation", sa.BigInteger(), nullable=False),
            sa.Column("tenant_binding_revision", sa.BigInteger(), nullable=False),
            sa.Column("issuer", sa.String(length=2048), nullable=False),
            sa.Column("subject", sa.String(length=255), nullable=False),
            sa.Column("keycloak_sid", sa.String(length=255), nullable=False),
            sa.Column("auth_generation", sa.BigInteger(), nullable=False),
            sa.Column("latest_full_auth_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked", sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column("terminal_reason", sa.String(length=64), nullable=True),
            sa.Column("deny_until", sa.DateTime(timezone=True), nullable=False),
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("created_by", sa.String(length=255), nullable=True),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("row_version", sa.Integer(), nullable=False),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.CheckConstraint(
                "terminal_reason IN ('absolute_expired', 'admission_revoked', "
                "'binding_changed', 'generation_superseded', 'idle_expired', "
                "'no_current_grant', 'recovery_changed', 'revoked')",
                name=op.f("ck_customer_session_admissions_terminal_reason_valid"),
            ),
            sa.CheckConstraint(
                "(revoked AND terminal_reason IS NOT NULL) OR (NOT revoked AND "
                "terminal_reason IS NULL)",
                name=op.f("ck_customer_session_admissions_terminal_pair"),
            ),
            sa.CheckConstraint(
                "auth_generation >= 1",
                name=op.f("ck_customer_session_admissions_generation_positive"),
            ),
            sa.CheckConstraint(
                "deleted_at IS NULL", name=op.f("ck_customer_session_admissions_retained")
            ),
            sa.CheckConstraint(
                "deny_until >= latest_full_auth_at",
                name=op.f("ck_customer_session_admissions_retention_horizon"),
            ),
            sa.CheckConstraint(
                "length(issuer) BETWEEN 1 AND 2048 AND length(subject) BETWEEN 1 "
                "AND 255 AND length(keycloak_sid) BETWEEN 1 AND 255",
                name=op.f("ck_customer_session_admissions_external_binding_present"),
            ),
            sa.CheckConstraint(
                "octet_length(issuer) + octet_length(subject) + octet_length(keycloak_sid) <= 2000",
                name=op.f("ck_customer_session_admissions_external_binding_index_bound"),
            ),
            sa.CheckConstraint(
                "principal_security_epoch >= 1 AND family_generation >= 1 AND "
                "tenant_binding_revision >= 1",
                name=op.f("ck_customer_session_admissions_captured_central_versions_positive"),
            ),
            sa.ForeignKeyConstraint(
                ["family_id", "principal_id", "issuer_id", "subject", "keycloak_sid"],
                [
                    "sbam.global_session_families.family_id",
                    "sbam.global_session_families.principal_id",
                    "sbam.global_session_families.issuer_id",
                    "sbam.global_session_families.subject",
                    "sbam.global_session_families.keycloak_sid",
                ],
                name=op.f("fk_customer_session_admissions_family_id_global_session_families"),
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["issuer_id", "issuer"],
                ["sbam.identity_issuers.issuer_id", "sbam.identity_issuers.issuer_uri"],
                name=op.f("fk_customer_session_admissions_issuer_id_identity_issuers"),
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "actor_id", "principal_id"],
                [
                    "sbam.tenant_principal_bindings.tenant_id",
                    "sbam.tenant_principal_bindings.user_id",
                    "sbam.tenant_principal_bindings.principal_id",
                ],
                name=op.f("fk_customer_session_admissions_tenant_id_tenant_principal_bindings"),
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "actor_id"],
                ["sbam.users.tenant_id", "sbam.users.id"],
                name=op.f("fk_customer_session_admissions_tenant_id_users"),
                ondelete="RESTRICT",
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_session_admissions")),
            sa.UniqueConstraint(
                "tenant_id",
                "actor_id",
                "id",
                name=op.f("uq_customer_session_admissions_tenant_id_actor_id_id"),
            ),
            sa.UniqueConstraint(
                "tenant_id",
                "issuer",
                "subject",
                "keycloak_sid",
                name=op.f("uq_customer_session_admissions_tenant_id_issuer_subject_keycloak_sid"),
            ),
            schema="sbam",
        )
        op.create_index(
            op.f("ix_customer_session_admissions_tenant_id"),
            "customer_session_admissions",
            ["tenant_id"],
            unique=False,
            schema="sbam",
        )
        op.create_table(
            "global_security_operations",
            sa.Column("operation_id", sa.Uuid(), nullable=False),
            sa.Column("principal_id", sa.Uuid(), nullable=False),
            sa.Column("family_id", sa.Uuid(), nullable=True),
            sa.Column("operation_kind", sa.String(length=32), nullable=False),
            sa.Column("request_key", sa.String(length=255), nullable=False),
            sa.Column("intent_fingerprint", sa.String(length=64), nullable=False),
            sa.Column("state", sa.String(length=16), nullable=False),
            sa.Column("result_fingerprint", sa.String(length=64), nullable=True),
            sa.Column("retain_until", sa.DateTime(timezone=True), nullable=False),
            sa.Column("audit_id", sa.Uuid(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("row_version", sa.Integer(), nullable=False),
            sa.CheckConstraint(
                "(operation_kind = 'REVOKE_FAMILY' AND family_id IS NOT NULL) OR "
                "(operation_kind != 'REVOKE_FAMILY' AND family_id IS NULL)",
                name=op.f("ck_global_security_operations_family_scope_pair"),
            ),
            sa.CheckConstraint(
                "(state = 'PENDING' AND result_fingerprint IS NULL AND audit_id IS "
                "NULL) OR (state != 'PENDING' AND result_fingerprint IS NOT NULL "
                "AND length(result_fingerprint) = 64 AND audit_id IS NOT NULL)",
                name=op.f("ck_global_security_operations_terminal_result_audited"),
            ),
            sa.CheckConstraint(
                "operation_kind IN ('DISABLE_PRINCIPAL', 'REVOKE_ALL', 'REVOKE_FAMILY')",
                name=op.f("ck_global_security_operations_operation_kind_valid"),
            ),
            sa.CheckConstraint(
                "state IN ('PENDING', 'COMMITTED', 'DENIED')",
                name=op.f("ck_global_security_operations_state_valid"),
            ),
            sa.CheckConstraint(
                "length(intent_fingerprint) = 64",
                name=op.f("ck_global_security_operations_intent_digest"),
            ),
            sa.CheckConstraint(
                "length(request_key) > 0",
                name=op.f("ck_global_security_operations_request_present"),
            ),
            sa.CheckConstraint(
                "retain_until >= created_at",
                name=op.f("ck_global_security_operations_retention_window"),
            ),
            sa.ForeignKeyConstraint(
                ["audit_id"],
                ["sbam.audit_log.id"],
                name=op.f("fk_global_security_operations_audit_id_audit_log"),
                ondelete="RESTRICT",
                initially="DEFERRED",
                deferrable=True,
            ),
            sa.ForeignKeyConstraint(
                ["family_id", "principal_id"],
                [
                    "sbam.global_session_families.family_id",
                    "sbam.global_session_families.principal_id",
                ],
                name=op.f("fk_global_security_operations_family_id_global_session_families"),
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["principal_id"],
                ["sbam.global_principals.principal_id"],
                name=op.f("fk_global_security_operations_principal_id_global_principals"),
                ondelete="RESTRICT",
            ),
            sa.PrimaryKeyConstraint("operation_id", name=op.f("pk_global_security_operations")),
            sa.UniqueConstraint(
                "principal_id",
                "operation_kind",
                "request_key",
                name=op.f("uq_global_security_operations_principal_id_operation_kind_request_key"),
            ),
            schema="sbam",
        )
        op.create_index(
            "ix_global_security_operations_principal",
            "global_security_operations",
            ["principal_id", "created_at", "operation_id"],
            unique=False,
            schema="sbam",
        )
        op.create_table(
            "customer_session_challenges",
            sa.Column("actor_id", sa.Uuid(), nullable=False),
            sa.Column("admission_id", sa.Uuid(), nullable=False),
            sa.Column("prior_generation", sa.BigInteger(), nullable=False),
            sa.Column("client_id", sa.String(length=255), nullable=False),
            sa.Column("context_key", sa.String(length=64), nullable=False),
            sa.Column("nonce_digest", sa.String(length=64), nullable=False),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("deny_until", sa.DateTime(timezone=True), nullable=False),
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("created_by", sa.String(length=255), nullable=True),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("row_version", sa.Integer(), nullable=False),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.CheckConstraint(
                "consumed_at IS NULL OR (consumed_at >= started_at AND consumed_at < expires_at)",
                name=op.f("ck_customer_session_challenges_consumption_window"),
            ),
            sa.CheckConstraint(
                "deleted_at IS NULL", name=op.f("ck_customer_session_challenges_retained")
            ),
            sa.CheckConstraint(
                "length(client_id) > 0 AND length(context_key) > 0",
                name=op.f("ck_customer_session_challenges_challenge_binding"),
            ),
            sa.CheckConstraint(
                "length(nonce_digest) = 64",
                name=op.f("ck_customer_session_challenges_digest_length"),
            ),
            sa.CheckConstraint(
                "prior_generation >= 1",
                name=op.f("ck_customer_session_challenges_generation_positive"),
            ),
            sa.CheckConstraint(
                "started_at < expires_at AND expires_at <= deny_until",
                name=op.f("ck_customer_session_challenges_challenge_window"),
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "actor_id", "admission_id"],
                [
                    "sbam.customer_session_admissions.tenant_id",
                    "sbam.customer_session_admissions.actor_id",
                    "sbam.customer_session_admissions.id",
                ],
                name=op.f("fk_customer_session_challenges_tenant_id_customer_session_admissions"),
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "actor_id"],
                ["sbam.users.tenant_id", "sbam.users.id"],
                name=op.f("fk_customer_session_challenges_tenant_id_users"),
                ondelete="RESTRICT",
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_session_challenges")),
            sa.UniqueConstraint(
                "tenant_id",
                "nonce_digest",
                name=op.f("uq_customer_session_challenges_tenant_id_nonce_digest"),
            ),
            schema="sbam",
        )
        op.create_index(
            op.f("ix_customer_session_challenges_tenant_id"),
            "customer_session_challenges",
            ["tenant_id"],
            unique=False,
            schema="sbam",
        )
        op.create_table(
            "customer_session_leases",
            sa.Column("actor_id", sa.Uuid(), nullable=False),
            sa.Column("admission_id", sa.Uuid(), nullable=False),
            sa.Column("project_id", sa.Uuid(), nullable=True),
            sa.Column("context_key", sa.String(length=64), nullable=False),
            sa.Column("client_id", sa.String(length=255), nullable=False),
            sa.Column("auth_generation", sa.BigInteger(), nullable=False),
            sa.Column("grant_epoch", sa.BigInteger(), nullable=False),
            sa.Column("recovery_generation", sa.BigInteger(), nullable=False),
            sa.Column("deployment_id", sa.String(length=255), nullable=False),
            sa.Column("initial_auth_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_interactive_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("step_up_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("idle_seconds", sa.Integer(), nullable=False),
            sa.Column("absolute_seconds", sa.Integer(), nullable=False),
            sa.Column("token_seconds", sa.Integer(), nullable=False),
            sa.Column("step_up_seconds", sa.Integer(), nullable=False),
            sa.Column("revoked", sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column("terminal_reason", sa.String(length=64), nullable=True),
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("created_by", sa.String(length=255), nullable=True),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.Column("row_version", sa.Integer(), nullable=False),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.CheckConstraint(
                "(project_id IS NULL AND context_key = 'tenant') OR (project_id IS "
                "NOT NULL AND context_key = 'project:' || CAST(project_id AS "
                "VARCHAR))",
                name=op.f("ck_customer_session_leases_context_binding"),
            ),
            sa.CheckConstraint(
                "terminal_reason IN ('absolute_expired', 'admission_revoked', "
                "'binding_changed', 'generation_superseded', 'idle_expired', "
                "'no_current_grant', 'recovery_changed', 'revoked')",
                name=op.f("ck_customer_session_leases_terminal_reason_valid"),
            ),
            sa.CheckConstraint(
                "(revoked AND terminal_reason IS NOT NULL) OR (NOT revoked AND "
                "terminal_reason IS NULL)",
                name=op.f("ck_customer_session_leases_terminal_pair"),
            ),
            sa.CheckConstraint(
                "auth_generation >= 1 AND grant_epoch >= 1 AND recovery_generation >= 1",
                name=op.f("ck_customer_session_leases_epochs_positive"),
            ),
            sa.CheckConstraint(
                "deleted_at IS NULL", name=op.f("ck_customer_session_leases_retained")
            ),
            sa.CheckConstraint(
                "idle_seconds > 0 AND idle_seconds <= absolute_seconds AND "
                "absolute_seconds <= 43200 AND token_seconds BETWEEN 120 AND 300 "
                "AND step_up_seconds BETWEEN 120 AND 300",
                name=op.f("ck_customer_session_leases_cumulative_caps"),
            ),
            sa.CheckConstraint(
                "initial_auth_at <= created_at AND created_at <= "
                "last_interactive_at AND last_interactive_at <= observed_at",
                name=op.f("ck_customer_session_leases_time_order"),
            ),
            sa.CheckConstraint(
                "length(client_id) > 0 AND length(deployment_id) > 0",
                name=op.f("ck_customer_session_leases_binding_present"),
            ),
            sa.CheckConstraint(
                "step_up_at IS NULL OR (step_up_at >= initial_auth_at AND "
                "step_up_at <= observed_at)",
                name=op.f("ck_customer_session_leases_step_up_order"),
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "actor_id", "admission_id"],
                [
                    "sbam.customer_session_admissions.tenant_id",
                    "sbam.customer_session_admissions.actor_id",
                    "sbam.customer_session_admissions.id",
                ],
                name=op.f("fk_customer_session_leases_tenant_id_customer_session_admissions"),
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "actor_id"],
                ["sbam.users.tenant_id", "sbam.users.id"],
                name=op.f("fk_customer_session_leases_tenant_id_users"),
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "project_id"],
                ["sbam.projects.tenant_id", "sbam.projects.id"],
                name=op.f("fk_customer_session_leases_tenant_id_projects"),
                ondelete="RESTRICT",
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_session_leases")),
            sa.UniqueConstraint(
                "tenant_id",
                "actor_id",
                "id",
                name=op.f("uq_customer_session_leases_tenant_id_actor_id_id"),
            ),
            sa.UniqueConstraint(
                "tenant_id",
                "admission_id",
                "auth_generation",
                "client_id",
                "context_key",
                name=op.f(
                    "uq_customer_session_leases_tenant_id_admission_id_auth_generation"
                    "_client_id_context_key"
                ),
            ),
            schema="sbam",
        )
        op.create_index(
            "ix_customer_session_leases_actor",
            "customer_session_leases",
            ["tenant_id", "actor_id"],
            unique=False,
            schema="sbam",
        )
        op.create_index(
            op.f("ix_customer_session_leases_tenant_id"),
            "customer_session_leases",
            ["tenant_id"],
            unique=False,
            schema="sbam",
        )
        # ### end Alembic commands ###
        for name in TABLES:
            bind.execute(sa.text('REVOKE ALL ON TABLE sbam."' + name + '" FROM PUBLIC'))
            if _legacy_runtime_role_exists(bind):
                # Integration fix: 0068 default privileges hand the legacy runtime role DML on
                # every new table. These authority tables are private; revoke that one known
                # grantee explicitly (any other grantee still triggers the refusal below).
                bind.execute(sa.text('REVOKE ALL ON TABLE sbam."' + name + '" FROM sbam_app'))
        for statement in _SECURITY_DDL:
            bind.execute(sa.text(statement))
        # Refuse unexpected default grants; no silent adoption of runtime authority.
        if bind.scalar(
            sa.text(
                "SELECT EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON "
                "n.oid=c.relnamespace "
                "CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a "
                "WHERE n.nspname='sbam' AND c.relname=ANY(:names) AND a.grantee<>c.relowner)"
            ),
            {"names": list(TABLES)},
        ):
            raise RuntimeError("unexpected session authority table grants require review")
        if bind.scalar(
            sa.text(
                "SELECT EXISTS(SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                "CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a "
                "WHERE n.nspname='sbam' AND p.proname='guard_central_security' "
                "AND a.grantee<>p.proowner)"
            )
        ):
            raise RuntimeError("unexpected session authority helper grants require review")


def downgrade() -> None:
    with _window():
        bind = op.get_bind()
        # Identifiers are fixed in this immutable revision, never caller supplied.
        for name in TABLES:
            bind.execute(sa.text('LOCK TABLE sbam."' + name + '" IN ACCESS EXCLUSIVE MODE NOWAIT'))
            if bind.scalar(
                sa.select(sa.exists(sa.select(1).select_from(sa.table(name, schema="sbam"))))
            ):
                raise RuntimeError("retained session authority evidence prevents downgrade")
        for name in reversed(TABLES):
            op.drop_table(name, schema="sbam")
        bind.execute(sa.text("DROP FUNCTION sbam.guard_central_security()"))
