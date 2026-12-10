"""Private immutable financial namespaces, historical prices and dispatch selections."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0088_price_catalog"
down_revision: str | Sequence[str] | None = "0087_metering_ingress"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "financial_accounts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("provider", sa.String(96), nullable=False),
        sa.Column("external_account_ref", sa.String(160), nullable=False),
        sa.Column("verification_sha256", sa.String(71), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint(
            "provider",
            "external_account_ref",
            name=op.f("uq_financial_accounts_provider_external_account_ref"),
        ),
        schema="sbam",
    )
    op.create_table(
        "usage_price_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "financial_account_id",
            sa.Uuid(),
            sa.ForeignKey("sbam.financial_accounts.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("fingerprint", sa.String(71), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "effective_from < effective_until", name=op.f("ck_usage_price_versions_valid_interval")
        ),
        sa.UniqueConstraint(
            "id",
            "financial_account_id",
            "model",
            "fingerprint",
            name="uq_usage_price_version_binding",
        ),
        schema="sbam",
    )
    op.create_index(
        "ix_usage_price_versions_account_model_start",
        "usage_price_versions",
        ["financial_account_id", "model", "effective_from"],
        schema="sbam",
    )
    op.create_table(
        "dispatch_price_bindings",
        sa.Column("attempt_id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("sbam.tenants.id", ondelete="RESTRICT")),
        sa.Column("price_version_id", sa.Uuid(), nullable=False),
        sa.Column("financial_account_id", sa.Uuid(), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("price_fingerprint", sa.String(71), nullable=False),
        sa.Column("pricing_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attribution", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["price_version_id", "financial_account_id", "model", "price_fingerprint"],
            [
                "sbam.usage_price_versions.id",
                "sbam.usage_price_versions.financial_account_id",
                "sbam.usage_price_versions.model",
                "sbam.usage_price_versions.fingerprint",
            ],
            name="fk_dispatch_price_exact_version",
            ondelete="RESTRICT",
        ),
        schema="sbam",
    )
    op.create_index(
        "ix_dispatch_price_bindings_tenant_created",
        "dispatch_price_bindings",
        ["tenant_id", "created_at", "attempt_id"],
        schema="sbam",
    )
    op.execute("""CREATE FUNCTION sbam.guard_price_catalog() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog AS $$
    DECLARE p sbam.usage_price_versions%ROWTYPE;
    BEGIN
      IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'price catalog evidence is immutable'; END IF;
      IF TG_TABLE_NAME='financial_accounts' THEN
        IF NEW.id='00000000-0000-0000-0000-000000000000'::uuid OR
           NEW.provider='' OR
           NEW.provider<>btrim(NEW.provider) OR
           octet_length(NEW.provider)>96 OR
           NEW.provider ~ '[[:cntrl:]]' OR
           NEW.external_account_ref='' OR
           NEW.external_account_ref<>btrim(NEW.external_account_ref) OR
           octet_length(NEW.external_account_ref)>160 OR
           NEW.external_account_ref ~ '[[:cntrl:]]' OR
           NEW.verification_sha256 !~ '^sha256:[0-9a-f]{64}$'
        THEN RAISE EXCEPTION 'invalid financial account namespace evidence'; END IF;
      ELSIF TG_TABLE_NAME='usage_price_versions' THEN
        IF NEW.id='00000000-0000-0000-0000-000000000000'::uuid OR
           NEW.fingerprint !~ '^sha256:[0-9a-f]{64}$' OR NEW.currency !~ '^[A-Z]{3}$' OR
           NEW.model='' OR
           NEW.model<>btrim(NEW.model) OR
           octet_length(NEW.model)>200 OR
           NEW.model ~ '[[:cntrl:]]' OR
           NEW.payload->>'schema' IS DISTINCT FROM 'bam.usage-estimate/half-even-12/v1' OR
           NEW.payload->>'id' IS DISTINCT FROM NEW.id::text OR
           NEW.payload->>'financial_account_id' IS DISTINCT FROM NEW.financial_account_id::text OR
           NEW.payload->>'model' IS DISTINCT FROM NEW.model OR
           NEW.payload->>'currency' IS DISTINCT FROM NEW.currency OR
           (NEW.payload->>'effective_from')::timestamptz IS DISTINCT FROM NEW.effective_from OR
           (NEW.payload->>'effective_until')::timestamptz IS DISTINCT FROM NEW.effective_until OR
           jsonb_typeof(NEW.payload->'rules') IS DISTINCT FROM 'array' OR
           jsonb_array_length(NEW.payload->'rules') NOT BETWEEN 1 AND 64
        THEN RAISE EXCEPTION 'invalid historical price projection'; END IF;
      ELSE
        PERFORM 1 FROM sbam.financial_accounts WHERE id=NEW.financial_account_id FOR SHARE;
        SELECT * INTO p FROM sbam.usage_price_versions WHERE id=NEW.price_version_id FOR KEY SHARE;
        IF NOT FOUND OR NEW.pricing_at<p.effective_from OR NEW.pricing_at>=p.effective_until OR
           NEW.attempt_id='00000000-0000-0000-0000-000000000000'::uuid OR
           jsonb_typeof(NEW.attribution) IS DISTINCT FROM 'array' OR
           jsonb_array_length(NEW.attribution)<>5 OR
           NEW.attribution->>0 IS DISTINCT FROM NEW.tenant_id::text OR
           (NEW.tenant_id IS NOT NULL AND
            NEW.attribution->>4 IS DISTINCT FROM NEW.attempt_id::text) OR
           (NEW.tenant_id IS NULL AND
            NEW.attribution IS DISTINCT FROM '[null,null,null,null,null]'::jsonb)
        THEN RAISE EXCEPTION 'invalid dispatch price/attribution projection'; END IF;
      END IF;
      RETURN NEW;
    END $$""")
    for table in ("financial_accounts", "usage_price_versions", "dispatch_price_bindings"):
        op.execute(f"REVOKE ALL ON sbam.{table} FROM PUBLIC")
        if op.get_bind().scalar(sa.text("SELECT to_regrole('sbam_app') IS NOT NULL")):
            op.execute(f"REVOKE ALL ON sbam.{table} FROM sbam_app")
        op.execute(
            f"CREATE TRIGGER {table}_guard BEFORE INSERT OR UPDATE OR DELETE "
            f"ON sbam.{table} FOR EACH ROW EXECUTE FUNCTION sbam.guard_price_catalog()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON sbam.{table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION sbam.guard_price_catalog()"
        )


def downgrade() -> None:
    op.execute(
        "LOCK TABLE sbam.financial_accounts,sbam.usage_price_versions,"
        "sbam.dispatch_price_bindings IN ACCESS EXCLUSIVE MODE NOWAIT"
    )
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS(SELECT 1 FROM sbam.financial_accounts) OR "
            "EXISTS(SELECT 1 FROM sbam.usage_price_versions) OR "
            "EXISTS(SELECT 1 FROM sbam.dispatch_price_bindings)"
        )
    ):
        raise RuntimeError(
            "retain financial namespace and historical price evidence; "
            "nonempty catalog cannot downgrade"
        )
    for table in ("dispatch_price_bindings", "usage_price_versions", "financial_accounts"):
        op.drop_table(table, schema="sbam")
    op.execute("DROP FUNCTION sbam.guard_price_catalog()")
