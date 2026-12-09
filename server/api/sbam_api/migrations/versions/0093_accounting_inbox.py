"""Owner-only tenant consumer receipts; pending effects may not commit.

Private local allocation, not an upstream revision reservation. No consumer activation.
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0093_accounting_inbox"
down_revision: str | Sequence[str] | None = "0092_user_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    """CREATE TABLE sbam.consumer_receipts (
      id UUID NOT NULL,
      consumer_id UUID NOT NULL,
      source_identity VARCHAR(71) NOT NULL,
      source_fingerprint VARCHAR(71) NOT NULL,
      tenant_id UUID NOT NULL,
      state VARCHAR(16) NOT NULL,
      effect_sha256 VARCHAR(71),
      created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
      CONSTRAINT pk_consumer_receipts PRIMARY KEY(id),
      CONSTRAINT uq_consumer_receipt_source UNIQUE(consumer_id,source_identity),
      CONSTRAINT ck_consumer_receipts_effect_state CHECK (
        (state='PENDING' AND effect_sha256 IS NULL) OR
        (state='APPLIED' AND effect_sha256 IS NOT NULL)),
      CONSTRAINT fk_consumer_receipts_tenant_id_tenants
        FOREIGN KEY(tenant_id) REFERENCES sbam.tenants(id) ON DELETE RESTRICT
    )""",
    """CREATE TABLE sbam.consumer_conflicts (
      id UUID NOT NULL,
      receipt_id UUID NOT NULL,
      tenant_id UUID NOT NULL,
      source_fingerprint VARCHAR(71) NOT NULL,
      created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
      CONSTRAINT pk_consumer_conflicts PRIMARY KEY(id),
      CONSTRAINT uq_consumer_conflict_replay UNIQUE(receipt_id,tenant_id,source_fingerprint),
      CONSTRAINT fk_consumer_conflicts_receipt_id_consumer_receipts
        FOREIGN KEY(receipt_id) REFERENCES sbam.consumer_receipts(id) ON DELETE RESTRICT,
      CONSTRAINT fk_consumer_conflicts_tenant_id_tenants
        FOREIGN KEY(tenant_id) REFERENCES sbam.tenants(id) ON DELETE RESTRICT
    )""",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.scalar(
        text("""SELECT EXISTS (
      SELECT 1 FROM pg_catalog.pg_default_acl d
      CROSS JOIN LATERAL pg_catalog.aclexplode(d.defaclacl) a
      WHERE d.defaclrole=current_user::regrole::oid
      AND d.defaclnamespace IN (0, 'sbam'::regnamespace::oid)
      AND d.defaclobjtype IN ('r','f') AND a.grantee<>d.defaclrole
      AND NOT (d.defaclobjtype='r' AND NOT a.is_grantable
        AND a.grantee=coalesce(to_regrole('sbam_app')::oid,0))
    )""")
    ):
        raise RuntimeError("unreviewed inbox table/function default privileges")
    if bind.scalar(
        text("""SELECT
      to_regclass('sbam.consumer_receipts') IS NOT NULL OR
      to_regclass('sbam.consumer_conflicts') IS NOT NULL OR
      to_regprocedure('sbam.guard_consumer_receipt()') IS NOT NULL OR
      to_regprocedure('sbam.guard_consumer_conflict()') IS NOT NULL OR
      to_regprocedure('sbam.require_applied_consumer_receipt()') IS NOT NULL
    """)
    ):
        raise RuntimeError("inbox target collision; no object adoption or repair")
    op.execute("LOCK TABLE sbam.tenants IN SHARE ROW EXCLUSIVE MODE NOWAIT")
    for ddl in TABLES:
        op.execute(ddl)
    for table in ("consumer_receipts", "consumer_conflicts"):
        op.execute(
            f"CREATE INDEX ix_{table}_tenant_id_created_at ON sbam.{table}(tenant_id,created_at)"
        )
        op.execute(f"REVOKE ALL ON sbam.{table} FROM PUBLIC")
        # 0068 installs this legacy default. Remove it before this transactional
        # DDL becomes visible; do not change other tables or global default ACLs.
        if bind.scalar(text("SELECT to_regrole('sbam_app') IS NOT NULL")):
            op.execute(f"REVOKE ALL ON sbam.{table} FROM sbam_app")
    if bind.scalar(
        text("""SELECT EXISTS (
      SELECT 1 FROM pg_catalog.pg_class c
      CROSS JOIN LATERAL pg_catalog.aclexplode(
        coalesce(c.relacl,pg_catalog.acldefault('r',c.relowner))) a
      WHERE c.oid IN ('sbam.consumer_receipts'::regclass,'sbam.consumer_conflicts'::regclass)
      AND a.grantee<>c.relowner
    )""")
    ):
        raise RuntimeError("inbox table ownership privileges are not private")
    op.execute("""CREATE FUNCTION sbam.guard_consumer_receipt() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog AS $$ BEGIN
      IF TG_OP IN ('DELETE','TRUNCATE') THEN
        RAISE EXCEPTION 'consumer receipt identity retained'; END IF;
      IF TG_OP='INSERT' THEN
        IF NEW.state<>'PENDING' OR NEW.effect_sha256 IS NOT NULL OR
           NEW.id='00000000-0000-0000-0000-000000000000'::uuid OR
           NEW.consumer_id='00000000-0000-0000-0000-000000000000'::uuid OR
           NEW.tenant_id='00000000-0000-0000-0000-000000000000'::uuid OR
           NEW.source_identity !~ '^sha256:[0-9a-f]{64}$' OR
           NEW.source_fingerprint !~ '^sha256:[0-9a-f]{64}$'
        THEN RAISE EXCEPTION 'invalid initial consumer receipt'; END IF;
      ELSE
        IF OLD.state<>'PENDING' OR NEW.state<>'APPLIED' OR
           NEW.effect_sha256 IS NULL OR NEW.effect_sha256 !~ '^sha256:[0-9a-f]{64}$' OR
           (to_jsonb(NEW)-ARRAY['state','effect_sha256']) IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['state','effect_sha256'])
        THEN RAISE EXCEPTION 'consumer receipt meaning is immutable'; END IF;
      END IF;
      RETURN NEW;
    END $$""")
    op.execute("""CREATE FUNCTION sbam.require_applied_consumer_receipt() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog AS $$ DECLARE applied boolean; BEGIN
      SELECT state='APPLIED' AND effect_sha256 IS NOT NULL INTO applied
      FROM sbam.consumer_receipts WHERE id=NEW.id;
      IF applied IS DISTINCT FROM true THEN
        RAISE EXCEPTION 'incomplete consumer effect cannot commit'; END IF;
      RETURN NULL;
    END $$""")
    op.execute("""CREATE FUNCTION sbam.guard_consumer_conflict() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog AS $$
      DECLARE accepted sbam.consumer_receipts%ROWTYPE; BEGIN
      IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'consumer quarantine retained'; END IF;
      SELECT * INTO accepted FROM sbam.consumer_receipts WHERE id=NEW.receipt_id FOR SHARE;
      IF NOT FOUND OR accepted.state<>'APPLIED' OR
         NEW.id='00000000-0000-0000-0000-000000000000'::uuid OR
         NEW.source_fingerprint !~ '^sha256:[0-9a-f]{64}$' OR
         (NEW.tenant_id=accepted.tenant_id AND NEW.source_fingerprint=accepted.source_fingerprint)
      THEN RAISE EXCEPTION 'invalid consumer quarantine'; END IF;
      RETURN NEW;
    END $$""")
    for table, function in (
        ("consumer_receipts", "guard_consumer_receipt"),
        ("consumer_conflicts", "guard_consumer_conflict"),
    ):
        op.execute(
            f"CREATE TRIGGER {table}_guard BEFORE INSERT OR UPDATE OR DELETE "
            f"ON sbam.{table} FOR EACH ROW EXECUTE FUNCTION sbam.{function}()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON sbam.{table} "
            f"FOR EACH STATEMENT EXECUTE FUNCTION sbam.{function}()"
        )
        op.execute(f"REVOKE ALL ON FUNCTION sbam.{function}() FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION sbam.require_applied_consumer_receipt() FROM PUBLIC")
    op.execute("""CREATE CONSTRAINT TRIGGER consumer_receipts_complete
      AFTER INSERT OR UPDATE ON sbam.consumer_receipts
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
      EXECUTE FUNCTION sbam.require_applied_consumer_receipt()""")


def downgrade() -> None:
    op.execute(
        "LOCK TABLE sbam.consumer_conflicts,sbam.consumer_receipts IN ACCESS EXCLUSIVE MODE NOWAIT"
    )
    if op.get_bind().scalar(
        text("""SELECT EXISTS(SELECT 1 FROM sbam.consumer_receipts)
      OR EXISTS(SELECT 1 FROM sbam.consumer_conflicts)""")
    ):
        raise RuntimeError("retained receipt/quarantine; nonempty inbox cannot downgrade")
    # No CASCADE: later consumers' dependencies must refuse atomically, not disappear.
    op.drop_table("consumer_conflicts", schema="sbam")
    op.drop_table("consumer_receipts", schema="sbam")
    for function in (
        "guard_consumer_conflict",
        "require_applied_consumer_receipt",
        "guard_consumer_receipt",
    ):
        op.execute(f"DROP FUNCTION sbam.{function}()")
