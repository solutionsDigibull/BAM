"""Retained actual economic expenses, corroborating receipts and private outbox.

DDL is a frozen PostgreSQL snapshot; no runtime imports of application models.
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0089_actual_expenses"
down_revision: str | Sequence[str] | None = "0088_price_catalog"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    """
CREATE TABLE sbam.producer_financial_bindings (
        producer_id UUID NOT NULL,
        financial_account_id UUID NOT NULL,
        verification_sha256 VARCHAR(71) NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_producer_financial_bindings PRIMARY KEY (producer_id),
        CONSTRAINT fk_producer_financial_bindings_producer_id_metering_producers FOREIGN
KEY(producer_id) REFERENCES sbam.metering_producers (id) ON DELETE RESTRICT,
        CONSTRAINT fk_producer_financial_bindings_financial_account_id_fin_651c FOREIGN
KEY(financial_account_id) REFERENCES sbam.financial_accounts (id) ON DELETE RESTRICT
)
""",
    """
CREATE TABLE sbam.expense_events (
        id UUID NOT NULL,
        financial_account_id UUID NOT NULL,
        source_generation VARCHAR(128) NOT NULL,
        economic_key VARCHAR(512) NOT NULL,
        tenant_id UUID,
        attribution JSONB NOT NULL,
        currency VARCHAR(3) NOT NULL,
        latest_sequence INTEGER NOT NULL,
        latest_revision INTEGER NOT NULL,
        net_amount NUMERIC(28, 12) NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_expense_events PRIMARY KEY (id),
        CONSTRAINT uq_expense_events_financial_account_id_source_generatio_851a UNIQUE
(financial_account_id, source_generation, economic_key),
        CONSTRAINT ck_expense_events_sequence_valid CHECK (latest_sequence BETWEEN 1 AND
2147483647),
        CONSTRAINT ck_expense_events_revision_valid CHECK (latest_revision BETWEEN 0 AND
2147483647),
        CONSTRAINT fk_expense_events_financial_account_id_financial_accounts FOREIGN
KEY(financial_account_id) REFERENCES sbam.financial_accounts (id) ON DELETE RESTRICT,
        CONSTRAINT fk_expense_events_tenant_id_tenants FOREIGN KEY(tenant_id) REFERENCES
sbam.tenants (id) ON DELETE RESTRICT
)
""",
    """
CREATE TABLE sbam.expense_postings (
        id UUID NOT NULL,
        event_id UUID NOT NULL,
        sequence INTEGER NOT NULL,
        source_revision INTEGER NOT NULL,
        observation_id UUID NOT NULL,
        fingerprint VARCHAR(71) NOT NULL,
        economic_evidence_sha256 VARCHAR(71) NOT NULL,
        verifier_version VARCHAR(160) NOT NULL,
        kind VARCHAR(16) NOT NULL,
        before_amount NUMERIC(28, 12) NOT NULL,
        target_amount NUMERIC(28, 12) NOT NULL,
        delta NUMERIC(29, 12) NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_expense_postings PRIMARY KEY (id),
        CONSTRAINT uq_expense_postings_event_id_source_revision UNIQUE (event_id,
source_revision),
        CONSTRAINT uq_expense_postings_event_id_sequence UNIQUE (event_id, sequence),
        CONSTRAINT uq_expense_posting_projection UNIQUE (event_id, sequence,
source_revision, target_amount),
        CONSTRAINT ck_expense_postings_version_valid CHECK (sequence BETWEEN 1 AND
2147483647 AND source_revision BETWEEN 0 AND 2147483647),
        CONSTRAINT ck_expense_postings_exact_delta CHECK (before_amount + delta =
target_amount),
        CONSTRAINT ck_expense_postings_kind_amount_valid CHECK ((kind='CREDIT' AND
target_amount<=0) OR (kind IN ('REPORT','CORRECTION') AND target_amount>=0)),
        CONSTRAINT fk_expense_postings_event_id_expense_events FOREIGN KEY(event_id)
REFERENCES sbam.expense_events (id) ON DELETE RESTRICT,
        CONSTRAINT fk_expense_postings_observation_id_usage_observations FOREIGN
KEY(observation_id) REFERENCES sbam.usage_observations (id) ON DELETE RESTRICT
)
""",
    """
CREATE TABLE sbam.expense_conflicts (
        id UUID NOT NULL,
        financial_account_id UUID NOT NULL,
        source_generation VARCHAR(128) NOT NULL,
        economic_key VARCHAR(512) NOT NULL,
        source_revision INTEGER NOT NULL,
        expected_sequence INTEGER NOT NULL,
        observation_id UUID NOT NULL,
        claimed_attribution JSONB NOT NULL,
        payload JSONB NOT NULL,
        fingerprint VARCHAR(71) NOT NULL,
        reason VARCHAR(32) NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_expense_conflicts PRIMARY KEY (id),
        CONSTRAINT uq_expense_conflict_identity UNIQUE (financial_account_id,
source_generation, economic_key, source_revision, fingerprint, reason),
        CONSTRAINT ck_expense_conflicts_reason_valid CHECK (reason IN
('STATEMENT_CONFLICT','ATTRIBUTION_MISMATCH','CURRENCY_MISMATCH','STALE_SEQUENCE','STALE_REVISION')),
        CONSTRAINT fk_expense_conflicts_financial_account_id_financial_accounts FOREIGN
KEY(financial_account_id) REFERENCES sbam.financial_accounts (id) ON DELETE RESTRICT,
        CONSTRAINT fk_expense_conflicts_observation_id_usage_observations FOREIGN
KEY(observation_id) REFERENCES sbam.usage_observations (id) ON DELETE RESTRICT
)
""",
    """
CREATE TABLE sbam.expense_outbox (
        id UUID NOT NULL,
        posting_id UUID,
        conflict_id UUID,
        kind VARCHAR(32) NOT NULL,
        attempts INTEGER DEFAULT '0' NOT NULL,
        dispatched_at TIMESTAMP WITH TIME ZONE,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_expense_outbox PRIMARY KEY (id),
        CONSTRAINT ck_expense_outbox_exactly_one_fact CHECK ((posting_id IS NOT NULL AND
conflict_id IS NULL AND kind='EXPENSE_POSTED') OR (posting_id IS NULL AND conflict_id IS
NOT NULL AND kind='EXPENSE_QUARANTINED')),
        CONSTRAINT ck_expense_outbox_attempts_nonnegative CHECK (attempts >= 0),
        CONSTRAINT uq_expense_outbox_posting_id UNIQUE (posting_id),
        CONSTRAINT fk_expense_outbox_posting_id_expense_postings FOREIGN KEY(posting_id)
REFERENCES sbam.expense_postings (id) ON DELETE RESTRICT,
        CONSTRAINT uq_expense_outbox_conflict_id UNIQUE (conflict_id),
        CONSTRAINT fk_expense_outbox_conflict_id_expense_conflicts FOREIGN
KEY(conflict_id) REFERENCES sbam.expense_conflicts (id) ON DELETE RESTRICT
)
""",
    """
CREATE TABLE sbam.expense_receipts (
        posting_id UUID NOT NULL,
        observation_id UUID NOT NULL,
        observation_fingerprint VARCHAR(71) NOT NULL,
        verifier_version VARCHAR(160) NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_expense_receipts PRIMARY KEY (posting_id, observation_id),
        CONSTRAINT fk_expense_receipts_posting_id_expense_postings FOREIGN
KEY(posting_id) REFERENCES sbam.expense_postings (id) ON DELETE RESTRICT,
        CONSTRAINT fk_expense_receipts_observation_id_usage_observations FOREIGN
KEY(observation_id) REFERENCES sbam.usage_observations (id) ON DELETE RESTRICT
)
""",
)
INDEXES = (
    """CREATE INDEX ix_expense_events_tenant_created ON sbam.expense_events (tenant_id,
created_at, id)""",
    """CREATE INDEX ix_expense_outbox_dispatched_at ON sbam.expense_outbox (dispatched_at)""",
)
DEFERRED_LINKS = (
    """ALTER TABLE sbam.expense_events ADD CONSTRAINT fk_expense_event_latest_posting FOREIGN
KEY(id, latest_sequence, latest_revision, net_amount) REFERENCES sbam.expense_postings
(event_id, sequence, source_revision, target_amount) DEFERRABLE INITIALLY DEFERRED""",
    """ALTER TABLE sbam.expense_postings ADD CONSTRAINT fk_expense_posting_outbox FOREIGN
KEY(id) REFERENCES sbam.expense_outbox (posting_id) DEFERRABLE INITIALLY DEFERRED""",
    """ALTER TABLE sbam.expense_conflicts ADD CONSTRAINT fk_expense_conflict_outbox FOREIGN
KEY(id) REFERENCES sbam.expense_outbox (conflict_id) DEFERRABLE INITIALLY DEFERRED""",
)


def upgrade() -> None:
    for ddl in (*TABLES, *INDEXES, *DEFERRED_LINKS):
        op.execute(ddl)
    op.execute("""CREATE FUNCTION sbam.guard_expense_event() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog AS $$ BEGIN
      IF TG_OP IN ('DELETE','TRUNCATE') THEN
        RAISE EXCEPTION 'economic identity cannot be reset'; END IF;
      IF TG_OP='INSERT' THEN
        IF NEW.latest_sequence<>1 OR
           NEW.source_generation='' OR octet_length(NEW.source_generation)>128 OR
           NEW.source_generation<>btrim(NEW.source_generation) OR
           NEW.source_generation ~ '[[:cntrl:]]' OR
           NEW.economic_key='' OR octet_length(NEW.economic_key)>512 OR
           NEW.economic_key<>btrim(NEW.economic_key) OR NEW.economic_key ~ '[[:cntrl:]]' OR
           NEW.currency !~ '^[A-Z]{3}$' OR
           jsonb_typeof(NEW.attribution) IS DISTINCT FROM 'array' OR
           jsonb_array_length(NEW.attribution)<>5 OR
           NEW.attribution->>0 IS DISTINCT FROM NEW.tenant_id::text OR
           (NEW.tenant_id IS NULL AND
             NEW.attribution IS DISTINCT FROM '[null,null,null,null,null]'::jsonb)
        THEN RAISE EXCEPTION 'invalid economic identity projection'; END IF;
      ELSE
        IF (to_jsonb(NEW)-ARRAY['latest_sequence','latest_revision','net_amount'])
           IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['latest_sequence','latest_revision','net_amount']) OR
           NEW.latest_sequence<>OLD.latest_sequence+1 OR
           NEW.latest_revision<=OLD.latest_revision
        THEN RAISE EXCEPTION 'economic identity immutable; revision must advance'; END IF;
      END IF;
      RETURN NEW;
    END $$""")
    op.execute("""CREATE FUNCTION sbam.guard_expense_fact() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog AS $$
    DECLARE e sbam.expense_events%ROWTYPE; previous sbam.expense_postings%ROWTYPE;
            raw sbam.usage_observations%ROWTYPE; account uuid;
    BEGIN
      IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'expense evidence is immutable'; END IF;
      IF TG_TABLE_NAME='producer_financial_bindings' THEN
        IF NEW.verification_sha256 !~ '^sha256:[0-9a-f]{64}$' THEN
          RAISE EXCEPTION 'invalid financial source verification'; END IF;
        RETURN NEW;
      END IF;
      SELECT * INTO raw FROM sbam.usage_observations WHERE id=NEW.observation_id;
      IF NOT FOUND THEN RAISE EXCEPTION 'accepted raw evidence is required'; END IF;
      SELECT financial_account_id INTO account FROM sbam.producer_financial_bindings
        WHERE producer_id=raw.producer_id;
      IF TG_TABLE_NAME='expense_conflicts' THEN
        IF account IS DISTINCT FROM NEW.financial_account_id OR
           NEW.fingerprint !~ '^sha256:[0-9a-f]{64}$' OR
           NEW.claimed_attribution IS DISTINCT FROM raw.payload->'attribution' OR
           jsonb_typeof(NEW.payload) IS DISTINCT FROM 'array' OR
           NEW.payload->>1 IS DISTINCT FROM NEW.financial_account_id::text OR
           NEW.payload->>2 IS DISTINCT FROM NEW.source_generation OR
           NEW.payload->>3 IS DISTINCT FROM NEW.economic_key OR
           (NEW.payload->>4)::integer IS DISTINCT FROM NEW.source_revision
        THEN RAISE EXCEPTION 'invalid quarantined expense source'; END IF;
        RETURN NEW;
      END IF;
      IF TG_TABLE_NAME='expense_receipts' THEN
        SELECT ev.* INTO e FROM sbam.expense_events ev
          JOIN sbam.expense_postings p ON p.event_id=ev.id WHERE p.id=NEW.posting_id;
        IF NOT FOUND OR account IS DISTINCT FROM e.financial_account_id OR
           NEW.observation_fingerprint IS DISTINCT FROM raw.fingerprint OR
           raw.payload->'attribution' IS DISTINCT FROM e.attribution OR
           NEW.verifier_version='' THEN
          RAISE EXCEPTION 'invalid corroborating expense receipt'; END IF;
        RETURN NEW;
      END IF;
      SELECT * INTO e FROM sbam.expense_events WHERE id=NEW.event_id FOR UPDATE;
      IF NOT FOUND OR account IS DISTINCT FROM e.financial_account_id OR
         raw.payload->'attribution' IS DISTINCT FROM e.attribution OR
         raw.payload->>'evidence_sha256' IS NULL OR
         NEW.fingerprint !~ '^sha256:[0-9a-f]{64}$' OR
         NEW.economic_evidence_sha256 !~ '^sha256:[0-9a-f]{64}$' OR
         NEW.verifier_version='' OR
         e.latest_sequence<>NEW.sequence OR e.latest_revision<>NEW.source_revision OR
         e.net_amount<>NEW.target_amount
      THEN RAISE EXCEPTION 'invalid expense posting or economic projection'; END IF;
      IF NEW.sequence=1 THEN
        IF NEW.before_amount<>0 THEN RAISE EXCEPTION 'initial expense must start at zero'; END IF;
      ELSE
        SELECT * INTO previous FROM sbam.expense_postings
          WHERE event_id=NEW.event_id AND sequence=NEW.sequence-1;
        IF NOT FOUND OR previous.target_amount<>NEW.before_amount OR
           previous.source_revision>=NEW.source_revision THEN
          RAISE EXCEPTION 'expense predecessor or revision is inconsistent'; END IF;
      END IF;
      RETURN NEW;
    END $$""")
    op.execute("""CREATE FUNCTION sbam.guard_expense_outbox() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog AS $$ BEGIN
      IF TG_OP IN ('DELETE','TRUNCATE') OR
         (to_jsonb(NEW)-ARRAY['dispatched_at','attempts']) IS DISTINCT FROM
         (to_jsonb(OLD)-ARRAY['dispatched_at','attempts']) OR NEW.attempts<OLD.attempts OR
         (OLD.dispatched_at IS NOT NULL AND
           NEW.dispatched_at IS DISTINCT FROM OLD.dispatched_at)
      THEN RAISE EXCEPTION 'expense outbox meaning is immutable'; END IF;
      RETURN NEW;
    END $$""")
    for table in (
        "producer_financial_bindings",
        "expense_events",
        "expense_postings",
        "expense_conflicts",
        "expense_receipts",
        "expense_outbox",
    ):
        function = (
            "guard_expense_event"
            if table == "expense_events"
            else "guard_expense_outbox"
            if table == "expense_outbox"
            else "guard_expense_fact"
        )
        operations = (
            "UPDATE OR DELETE" if table == "expense_outbox" else "INSERT OR UPDATE OR DELETE"
        )
        op.execute(f"REVOKE ALL ON sbam.{table} FROM PUBLIC")
        if op.get_bind().scalar(text("SELECT to_regrole('sbam_app') IS NOT NULL")):
            op.execute(f"REVOKE ALL ON sbam.{table} FROM sbam_app")
        op.execute(
            f"CREATE TRIGGER {table}_guard BEFORE {operations} ON sbam.{table} "
            f"FOR EACH ROW EXECUTE FUNCTION sbam.{function}()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON sbam.{table} "
            f"FOR EACH STATEMENT EXECUTE FUNCTION sbam.{function}()"
        )


def downgrade() -> None:
    op.execute(
        "LOCK TABLE sbam.producer_financial_bindings,sbam.expense_events,"
        "sbam.expense_postings,sbam.expense_conflicts,sbam.expense_receipts,"
        "sbam.expense_outbox IN ACCESS EXCLUSIVE MODE NOWAIT"
    )
    if op.get_bind().scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM sbam.producer_financial_bindings) OR "
            "EXISTS(SELECT 1 FROM sbam.expense_events) OR "
            "EXISTS(SELECT 1 FROM sbam.expense_postings) OR "
            "EXISTS(SELECT 1 FROM sbam.expense_conflicts) OR "
            "EXISTS(SELECT 1 FROM sbam.expense_receipts) OR "
            "EXISTS(SELECT 1 FROM sbam.expense_outbox)"
        )
    ):
        raise RuntimeError(
            "retain economic identities/evidence; nonempty expenses cannot downgrade"
        )
    for table, constraint in (
        ("expense_events", "fk_expense_event_latest_posting"),
        ("expense_postings", "fk_expense_posting_outbox"),
        ("expense_conflicts", "fk_expense_conflict_outbox"),
    ):
        op.drop_constraint(constraint, table, schema="sbam", type_="foreignkey")
    for table in (
        "expense_receipts",
        "expense_outbox",
        "expense_conflicts",
        "expense_postings",
        "expense_events",
        "producer_financial_bindings",
    ):
        op.drop_table(table, schema="sbam")
    for function in ("guard_expense_event", "guard_expense_fact", "guard_expense_outbox"):
        op.execute(f"DROP FUNCTION sbam.{function}()")
