"""Private immutable physical observations, quarantine and local transactional outbox."""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0087_metering_ingress"
down_revision: str | Sequence[str] | None = "0086_object_source_scope"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _fact_columns() -> list[sa.Column[Any]]:
    return [
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "producer_id",
            sa.Uuid(),
            sa.ForeignKey("sbam.metering_producers.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("source_generation", sa.String(128), nullable=False),
        sa.Column("external_event_key", sa.String(512), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("identity_digest", sa.String(71), nullable=False),
        sa.Column("fingerprint", sa.String(71), nullable=False),
        sa.Column("payload", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "metering_producers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("source_system", sa.String(96), nullable=False),
        sa.Column("account_ref", sa.String(160), nullable=False),
        sa.Column("stream_name", sa.String(96), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint(
            "source_system",
            "account_ref",
            "stream_name",
            name=op.f("uq_metering_producers_source_system_account_ref_stream_name"),
        ),
        schema="sbam",
    )
    op.create_table(
        "usage_observations",
        *_fact_columns(),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("sbam.tenants.id", ondelete="RESTRICT")),
        sa.Column("attempt_id", sa.Uuid()),
        sa.Column("source_observed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint(
            "producer_id",
            "source_generation",
            "external_event_key",
            "revision",
            name=op.f(
                "uq_usage_observations_producer_id_source_generation_external_event_key_revision"
            ),
        ),
        sa.UniqueConstraint("identity_digest", name=op.f("uq_usage_observations_identity_digest")),
        sa.CheckConstraint(
            "revision BETWEEN 0 AND 2147483647", name=op.f("ck_usage_observations_revision_valid")
        ),
        schema="sbam",
    )
    op.create_index(
        "ix_usage_observations_tenant_received",
        "usage_observations",
        ["tenant_id", "received_at", "id"],
        schema="sbam",
    )
    op.create_table(
        "usage_conflicts",
        *_fact_columns(),
        sa.Column("claimed_tenant_id", sa.Uuid()),
        sa.Column(
            "accepted_id",
            sa.Uuid(),
            sa.ForeignKey("sbam.usage_observations.id", ondelete="RESTRICT"),
        ),
        sa.Column("reason", sa.String(32), nullable=False),
        sa.UniqueConstraint(
            "producer_id",
            "source_generation",
            "external_event_key",
            "revision",
            "fingerprint",
            "reason",
            name=op.f(
                "uq_usage_conflicts_producer_id_source_generation_external_event_key_revisi"
                "on_fingerprint_reason"
            ),
        ),
        sa.CheckConstraint(
            "revision BETWEEN 0 AND 2147483647", name=op.f("ck_usage_conflicts_revision_valid")
        ),
        sa.CheckConstraint(
            "reason IN "
            "('ATTRIBUTION_UNKNOWN','ATTRIBUTION_MISMATCH','PAYLOAD_CONFLICT','IDENTITY"
            "_COLLISION')",
            name=op.f("ck_usage_conflicts_reason_valid"),
        ),
        schema="sbam",
    )
    op.create_table(
        "metering_outbox",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "accepted_id",
            sa.Uuid(),
            sa.ForeignKey("sbam.usage_observations.id", ondelete="RESTRICT"),
        ),
        sa.Column(
            "conflict_id", sa.Uuid(), sa.ForeignKey("sbam.usage_conflicts.id", ondelete="RESTRICT")
        ),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("dispatched_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("accepted_id", name=op.f("uq_metering_outbox_accepted_id")),
        sa.UniqueConstraint("conflict_id", name=op.f("uq_metering_outbox_conflict_id")),
        sa.CheckConstraint(
            "(accepted_id IS NOT NULL AND conflict_id IS NULL AND "
            "kind='OBSERVATION_ACCEPTED') OR (accepted_id IS NULL AND conflict_id IS "
            "NOT NULL AND kind='OBSERVATION_QUARANTINED')",
            name=op.f("ck_metering_outbox_exactly_one_fact"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_metering_outbox_attempts_nonnegative")),
        schema="sbam",
    )
    op.create_index(
        "ix_metering_outbox_dispatched_at", "metering_outbox", ["dispatched_at"], schema="sbam"
    )
    for table, column in (
        ("usage_observations", "accepted_id"),
        ("usage_conflicts", "conflict_id"),
    ):
        op.create_foreign_key(
            "fk_" + table + "_outbox",
            table,
            "metering_outbox",
            ["id"],
            [column],
            source_schema="sbam",
            referent_schema="sbam",
            deferrable=True,
            initially="DEFERRED",
        )
    for table in ("metering_producers", "usage_observations", "usage_conflicts", "metering_outbox"):
        op.execute(f"REVOKE ALL ON TABLE sbam.{table} FROM PUBLIC")
        if op.get_bind().scalar(sa.text("SELECT to_regrole('sbam_app') IS NOT NULL")):
            op.execute(f"REVOKE ALL ON TABLE sbam.{table} FROM sbam_app")
    op.execute("""CREATE FUNCTION sbam.guard_usage_fact() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog AS $$ DECLARE claimed text; BEGIN
      IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'physical measurement evidence is immutable'; END IF;
      IF octet_length(NEW.source_generation) NOT BETWEEN 1 AND 128 OR
         octet_length(NEW.external_event_key) NOT BETWEEN 1 AND 512 OR
         NEW.identity_digest !~ '^sha256:[0-9a-f]{64}$' OR
         NEW.fingerprint !~ '^sha256:[0-9a-f]{64}$' OR
         (NEW.payload->>'schema') IS DISTINCT FROM 'bam.physical-observation/v1' OR
         (NEW.payload->>'key') IS DISTINCT FROM NEW.identity_digest OR
         jsonb_typeof(NEW.payload->'attribution') IS DISTINCT FROM 'array' OR
         jsonb_array_length(NEW.payload->'attribution')<>5 OR
         jsonb_typeof(NEW.payload->'measurements') IS DISTINCT FROM 'array' OR
         jsonb_array_length(NEW.payload->'measurements') NOT BETWEEN 1 AND 64 THEN
         RAISE EXCEPTION 'physical measurement payload binding is invalid'; END IF;
      IF TG_TABLE_NAME='usage_observations' THEN
        claimed:=to_jsonb(NEW)->>'tenant_id';
        IF (NEW.payload->>'source_observed_at')::timestamptz IS DISTINCT FROM
           (to_jsonb(NEW)->>'source_observed_at')::timestamptz THEN
          RAISE EXCEPTION 'physical measurement source time binding is invalid'; END IF;
        IF (NEW.payload->'attribution'->>4) IS DISTINCT FROM (to_jsonb(NEW)->>'attempt_id') THEN
          RAISE EXCEPTION 'physical measurement attempt binding is invalid'; END IF;
      ELSE claimed:=to_jsonb(NEW)->>'claimed_tenant_id'; END IF;
      IF (NEW.payload->'attribution'->>0) IS DISTINCT FROM claimed THEN
        RAISE EXCEPTION 'physical measurement tenant binding is invalid'; END IF;
      RETURN NEW;
    END $$""")
    for table in ("usage_observations", "usage_conflicts"):
        op.execute(
            f"CREATE TRIGGER usage_fact_guard BEFORE INSERT OR UPDATE OR DELETE ON sbam.{table} "
            "FOR EACH ROW EXECUTE FUNCTION sbam.guard_usage_fact()"
        )
        op.execute(
            f"CREATE TRIGGER usage_fact_no_truncate BEFORE TRUNCATE ON sbam.{table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION sbam.guard_usage_fact()"
        )
    op.execute("""CREATE FUNCTION sbam.guard_metering_producer() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog AS $$ BEGIN
      IF TG_OP IN ('DELETE','TRUNCATE') OR (to_jsonb(NEW)-'enabled') IS DISTINCT FROM
         (to_jsonb(OLD)-'enabled') THEN RAISE EXCEPTION 'producer namespace is immutable'; END IF;
      RETURN NEW;
    END $$""")
    op.execute(
        "CREATE TRIGGER metering_producer_guard BEFORE UPDATE OR DELETE ON "
        "sbam.metering_producers FOR EACH ROW EXECUTE FUNCTION "
        "sbam.guard_metering_producer()"
    )
    op.execute(
        "CREATE TRIGGER metering_producer_no_truncate BEFORE TRUNCATE ON "
        "sbam.metering_producers FOR EACH STATEMENT EXECUTE FUNCTION "
        "sbam.guard_metering_producer()"
    )
    op.execute("""CREATE FUNCTION sbam.guard_metering_outbox() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog AS $$ BEGIN
      IF TG_OP IN ('DELETE','TRUNCATE') OR
         (to_jsonb(NEW)-ARRAY['dispatched_at','attempts']) IS DISTINCT FROM
         (to_jsonb(OLD)-ARRAY['dispatched_at','attempts']) OR NEW.attempts<OLD.attempts OR
         (OLD.dispatched_at IS NOT NULL AND NEW.dispatched_at IS DISTINCT FROM OLD.dispatched_at)
         THEN RAISE EXCEPTION 'metering outbox meaning is immutable'; END IF;
      RETURN NEW;
    END $$""")
    op.execute(
        "CREATE TRIGGER metering_outbox_guard BEFORE UPDATE OR DELETE ON "
        "sbam.metering_outbox FOR EACH ROW EXECUTE FUNCTION "
        "sbam.guard_metering_outbox()"
    )
    op.execute(
        "CREATE TRIGGER metering_outbox_no_truncate BEFORE TRUNCATE ON "
        "sbam.metering_outbox FOR EACH STATEMENT EXECUTE FUNCTION "
        "sbam.guard_metering_outbox()"
    )


def downgrade() -> None:
    op.execute(
        "LOCK TABLE "
        "sbam.metering_producers,sbam.usage_observations,sbam.usage_conflicts,sbam."
        "metering_outbox IN ACCESS EXCLUSIVE MODE NOWAIT"
    )
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS(SELECT 1 FROM sbam.metering_producers) OR EXISTS(SELECT 1 "
            "FROM sbam.usage_observations) OR EXISTS(SELECT 1 FROM "
            "sbam.usage_conflicts) OR EXISTS(SELECT 1 FROM sbam.metering_outbox)"
        )
    ):
        raise RuntimeError(
            "retain physical observation identity/evidence; nonempty ingress cannot downgrade"
        )
    for table in ("usage_observations", "usage_conflicts"):
        op.drop_constraint("fk_" + table + "_outbox", table, schema="sbam", type_="foreignkey")
    for table in ("metering_outbox", "usage_conflicts", "usage_observations", "metering_producers"):
        op.drop_table(table, schema="sbam")
    for name in ("guard_usage_fact", "guard_metering_producer", "guard_metering_outbox"):
        op.execute("DROP FUNCTION sbam." + name + "()")
