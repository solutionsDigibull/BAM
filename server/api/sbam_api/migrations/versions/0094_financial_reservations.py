"""Disabled owner-only retained financial exposure; frozen local DDL, no runtime grants."""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0094_financial_reservations"
down_revision: str | Sequence[str] | None = "0093_accounting_inbox"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RELATIONS = ("financial_budgets", "financial_reservations", "financial_budget_events")
FUNCTIONS = (
    "guard_financial_budget",
    "guard_financial_reservation",
    "guard_financial_event",
    "check_financial_projection",
)

TABLES = (
    """CREATE TABLE sbam.financial_budgets (
    id UUID NOT NULL,
    financial_account_id UUID NOT NULL,
    currency VARCHAR(3) NOT NULL,
    cap NUMERIC(28, 12) NOT NULL,
    net_expense NUMERIC(38, 12) NOT NULL,
    held NUMERIC(38, 12) NOT NULL,
    policy_sha256 VARCHAR(71) NOT NULL,
    revision BIGINT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    CONSTRAINT pk_financial_budgets PRIMARY KEY (id),
        CONSTRAINT uq_financial_budgets_financial_account_id_currency UNIQUE
      (financial_account_id, currency),
    CONSTRAINT ck_financial_budgets_projection_valid CHECK (cap>=0 AND held>=0 AND revision>=1),
        CONSTRAINT fk_financial_budgets_financial_account_id_financial_accounts FOREIGN
      KEY(financial_account_id) REFERENCES sbam.financial_accounts (id) ON DELETE RESTRICT
)""",
    """CREATE TABLE sbam.financial_reservations (
    id UUID NOT NULL,
    budget_id UUID NOT NULL,
    dispatch_id UUID NOT NULL,
    tenant_id UUID,
    amount NUMERIC(28, 12) NOT NULL,
    admission_sha256 VARCHAR(71) NOT NULL,
    state VARCHAR(16) NOT NULL,
    revision BIGINT NOT NULL,
    claim_id UUID,
    admitted_at TIMESTAMP WITH TIME ZONE NOT NULL,
    changed_at TIMESTAMP WITH TIME ZONE NOT NULL,
    CONSTRAINT pk_financial_reservations PRIMARY KEY (id),
    CONSTRAINT uq_financial_reservations_dispatch_id UNIQUE (dispatch_id),
    CONSTRAINT ck_financial_reservations_amount_revision_valid CHECK (amount>=0 AND revision>=1),
        CONSTRAINT ck_financial_reservations_claim_state_valid CHECK ((state IN
      ('HELD','RELEASED') AND claim_id IS NULL) OR (state IN ('CLAIMED','UNCERTAIN') AND claim_id IS
      NOT NULL)),
        CONSTRAINT fk_financial_reservations_budget_id_financial_budgets FOREIGN KEY(budget_id)
      REFERENCES sbam.financial_budgets (id) ON DELETE RESTRICT,
        CONSTRAINT fk_financial_reservations_dispatch_id_dispatch_price_bindings FOREIGN
      KEY(dispatch_id) REFERENCES sbam.dispatch_price_bindings (attempt_id) ON DELETE RESTRICT,
        CONSTRAINT fk_financial_reservations_tenant_id_tenants FOREIGN KEY(tenant_id) REFERENCES
      sbam.tenants (id) ON DELETE RESTRICT
)""",
    """CREATE INDEX ix_financial_reservations_budget_state ON sbam.financial_reservations
      (budget_id, state, id)""",
    """CREATE INDEX ix_financial_reservations_tenant_created ON sbam.financial_reservations
      (tenant_id, admitted_at, id)""",
    """CREATE TABLE sbam.financial_budget_events (
    id UUID NOT NULL,
    budget_id UUID NOT NULL,
    operation_id UUID NOT NULL,
    fingerprint VARCHAR(71) NOT NULL,
    kind VARCHAR(16) NOT NULL,
    revision BIGINT NOT NULL,
    reservation_id UUID,
    reservation_revision BIGINT,
    posting_id UUID,
    next_state VARCHAR(16),
    held_delta NUMERIC(38, 12) NOT NULL,
    expense_delta NUMERIC(38, 12) NOT NULL,
    held_after NUMERIC(38, 12) NOT NULL,
    expense_after NUMERIC(38, 12) NOT NULL,
    recorded_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    CONSTRAINT pk_financial_budget_events PRIMARY KEY (id),
    CONSTRAINT uq_financial_budget_events_budget_id_operation_id UNIQUE (budget_id, operation_id),
    CONSTRAINT uq_financial_budget_events_budget_id_revision UNIQUE (budget_id, revision),
    CONSTRAINT uq_financial_budget_events_budget_id_posting_id UNIQUE (budget_id, posting_id),
        CONSTRAINT uq_financial_budget_events_reservation_id_reservation_revision UNIQUE
      (reservation_id, reservation_revision),
    CONSTRAINT ck_financial_budget_events_projection_valid CHECK (revision>=2 AND held_after>=0),
        CONSTRAINT ck_financial_budget_events_source_kind_valid CHECK ((kind='EXPENSE' AND
      posting_id IS NOT NULL AND reservation_id IS NULL AND reservation_revision IS NULL AND
      next_state IS NULL) OR (kind IN ('ADMIT','CLAIM','UNCERTAIN','CANCEL') AND posting_id IS NULL
      AND reservation_id IS NOT NULL AND reservation_revision IS NOT NULL AND next_state IS NOT
      NULL)),
        CONSTRAINT fk_financial_budget_events_budget_id_financial_budgets FOREIGN KEY(budget_id)
      REFERENCES sbam.financial_budgets (id) ON DELETE RESTRICT,
        CONSTRAINT fk_financial_budget_events_reservation_id_financial_res_4bd1 FOREIGN
      KEY(reservation_id) REFERENCES sbam.financial_reservations (id) ON DELETE RESTRICT,
        CONSTRAINT fk_financial_budget_events_posting_id_expense_postings FOREIGN KEY(posting_id)
      REFERENCES sbam.expense_postings (id) ON DELETE RESTRICT
)""",
    """CREATE INDEX ix_financial_budget_events_recorded ON sbam.financial_budget_events
      (budget_id, recorded_at, id)""",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.scalar(
        text("""SELECT EXISTS (
      SELECT 1 FROM pg_catalog.pg_default_acl d
      CROSS JOIN LATERAL pg_catalog.aclexplode(d.defaclacl) a
      WHERE d.defaclrole=current_user::regrole::oid
      AND d.defaclnamespace IN (0,'sbam'::regnamespace::oid)
      AND d.defaclobjtype IN ('r','f') AND a.grantee<>d.defaclrole
      AND NOT (d.defaclobjtype='r' AND NOT a.is_grantable
        AND a.grantee=coalesce(to_regrole('sbam_app')::oid,0))
    )""")
    ):
        raise RuntimeError("unreviewed financial reservation default privileges")
    for name in RELATIONS:
        if bind.scalar(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": "sbam." + name}):
            raise RuntimeError("financial reservation target collision; no adoption")
    for name in FUNCTIONS:
        if bind.scalar(
            text("SELECT to_regprocedure(:name) IS NOT NULL"), {"name": "sbam." + name + "()"}
        ):
            raise RuntimeError("financial guard target collision; no adoption")
    op.execute("""LOCK TABLE sbam.financial_accounts,sbam.usage_price_versions,
      sbam.dispatch_price_bindings,sbam.tenants,sbam.expense_events,sbam.expense_postings,
      sbam.expense_receipts IN SHARE ROW EXCLUSIVE MODE NOWAIT""")
    for ddl in TABLES:
        op.execute(ddl)
    for name in RELATIONS:
        op.execute(f"REVOKE ALL ON sbam.{name} FROM PUBLIC")
        if bind.scalar(text("SELECT to_regrole('sbam_app') IS NOT NULL")):
            op.execute(f"REVOKE ALL ON sbam.{name} FROM sbam_app")
    if bind.scalar(
        text("""SELECT EXISTS (
      SELECT 1 FROM pg_catalog.pg_class c
      CROSS JOIN LATERAL pg_catalog.aclexplode(
        coalesce(c.relacl,pg_catalog.acldefault('r',c.relowner))) a
      WHERE c.relnamespace='sbam'::regnamespace
      AND c.relname IN ('financial_budgets','financial_reservations','financial_budget_events')
      AND a.grantee<>c.relowner)""")
    ):
        raise RuntimeError("financial reservation tables must remain owner-only")
    op.execute("""CREATE FUNCTION sbam.guard_financial_budget() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog AS $$ BEGIN
      IF TG_OP IN ('DELETE','TRUNCATE') THEN
        RAISE EXCEPTION 'financial exposure identity retained'; END IF;
      IF TG_OP='INSERT' THEN
        IF NEW.revision<>1 OR NEW.net_expense<>0 OR NEW.held<>0 OR
           NEW.currency !~ '^[A-Z]{3}$' OR NEW.policy_sha256 !~ '^sha256:[0-9a-f]{64}$' OR
           NEW.id='00000000-0000-0000-0000-000000000000'::uuid
        THEN RAISE EXCEPTION 'invalid initial exposure guard'; END IF;
      ELSE
        IF NEW.revision<>OLD.revision+1 OR
          (to_jsonb(NEW)-ARRAY['net_expense','held','revision']) IS DISTINCT FROM
          (to_jsonb(OLD)-ARRAY['net_expense','held','revision'])
        THEN RAISE EXCEPTION 'financial policy identity retained; exact revision required'; END IF;
      END IF;
      RETURN NEW;
    END $$""")
    op.execute("""CREATE FUNCTION sbam.guard_financial_reservation() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog AS $$
      DECLARE budget sbam.financial_budgets%ROWTYPE;
              dispatch sbam.dispatch_price_bindings%ROWTYPE; currency text;
      BEGIN
      IF TG_OP IN ('DELETE','TRUNCATE') THEN
        RAISE EXCEPTION 'reservation exposure retained'; END IF;
      IF TG_OP='INSERT' THEN
        SELECT * INTO budget FROM sbam.financial_budgets WHERE id=NEW.budget_id;
        IF NOT FOUND THEN RAISE EXCEPTION 'financial guard missing'; END IF;
        SELECT * INTO dispatch FROM sbam.dispatch_price_bindings WHERE attempt_id=NEW.dispatch_id;
        IF NOT FOUND THEN RAISE EXCEPTION 'original dispatch missing'; END IF;
        SELECT p.currency INTO currency FROM sbam.usage_price_versions p
          WHERE p.id=dispatch.price_version_id;
        IF NEW.state<>'HELD' OR NEW.revision<>1 OR NEW.claim_id IS NOT NULL OR
           NEW.changed_at<>NEW.admitted_at OR NEW.admission_sha256 !~ '^sha256:[0-9a-f]{64}$' OR
           NEW.tenant_id IS DISTINCT FROM dispatch.tenant_id OR
           budget.financial_account_id<>dispatch.financial_account_id OR
           currency IS DISTINCT FROM budget.currency OR
           NEW.id='00000000-0000-0000-0000-000000000000'::uuid
        THEN RAISE EXCEPTION 'invalid immutable reservation binding'; END IF;
      ELSE
        IF NEW.revision<>OLD.revision+1 OR NEW.changed_at<OLD.changed_at OR
          (to_jsonb(NEW)-ARRAY['state','revision','claim_id','changed_at']) IS DISTINCT FROM
          (to_jsonb(OLD)-ARRAY['state','revision','claim_id','changed_at']) OR
          NOT ((OLD.state='HELD' AND NEW.state IN ('CLAIMED','RELEASED')) OR
               (OLD.state='CLAIMED' AND NEW.state='UNCERTAIN' AND NEW.claim_id=OLD.claim_id))
        THEN RAISE EXCEPTION 'invalid exposure transition; unknown liability retained'; END IF;
      END IF;
      RETURN NEW;
    END $$""")
    op.execute("""CREATE FUNCTION sbam.guard_financial_event() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog AS $$
      DECLARE budget sbam.financial_budgets%ROWTYPE;
        prior sbam.financial_budget_events%ROWTYPE;
        hold sbam.financial_reservations%ROWTYPE;
        previous_hold sbam.financial_budget_events%ROWTYPE;
        posting sbam.expense_postings%ROWTYPE; economic sbam.expense_events%ROWTYPE;
        before_held numeric=0; before_expense numeric=0;
      BEGIN
      IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'financial transition evidence retained'; END IF;
      SELECT * INTO budget FROM sbam.financial_budgets WHERE id=NEW.budget_id FOR UPDATE;
      IF NOT FOUND OR NEW.fingerprint !~ '^sha256:[0-9a-f]{64}$' OR
         NEW.operation_id='00000000-0000-0000-0000-000000000000'::uuid
      THEN RAISE EXCEPTION 'invalid financial transition identity'; END IF;
      IF NEW.revision>2 THEN
        SELECT * INTO prior FROM sbam.financial_budget_events
          WHERE budget_id=NEW.budget_id AND revision=NEW.revision-1;
        IF NOT FOUND THEN RAISE EXCEPTION 'financial predecessor missing'; END IF;
        before_held=prior.held_after; before_expense=prior.expense_after;
      END IF;
      IF NEW.held_after<>before_held+NEW.held_delta OR
         NEW.expense_after<>before_expense+NEW.expense_delta OR
         NEW.revision<>budget.revision OR NEW.held_after<>budget.held OR
         NEW.expense_after<>budget.net_expense
      THEN RAISE EXCEPTION 'financial projection and evidence must agree'; END IF;
      IF NEW.kind='EXPENSE' THEN
        SELECT * INTO posting FROM sbam.expense_postings WHERE id=NEW.posting_id;
        IF NOT FOUND THEN RAISE EXCEPTION 'accepted expense posting missing'; END IF;
        SELECT * INTO economic FROM sbam.expense_events WHERE id=posting.event_id;
        IF economic.financial_account_id<>budget.financial_account_id OR
           economic.currency<>budget.currency OR NEW.held_delta<>0 OR
           NEW.expense_delta<>posting.delta OR NOT EXISTS(
             SELECT 1 FROM sbam.expense_receipts r WHERE r.posting_id=posting.id
               AND r.observation_id=posting.observation_id)
        THEN RAISE EXCEPTION 'financial expense evidence mismatch'; END IF;
      ELSE
        SELECT * INTO hold FROM sbam.financial_reservations WHERE id=NEW.reservation_id;
        IF NOT FOUND OR hold.budget_id<>NEW.budget_id OR NEW.expense_delta<>0 OR
           NEW.next_state<>hold.state OR NEW.reservation_revision<>hold.revision
        THEN RAISE EXCEPTION 'reservation transition evidence mismatch'; END IF;
        IF NEW.reservation_revision>1 THEN
          SELECT * INTO previous_hold FROM sbam.financial_budget_events
            WHERE reservation_id=hold.id AND reservation_revision=NEW.reservation_revision-1;
          IF NOT FOUND THEN RAISE EXCEPTION 'reservation predecessor missing'; END IF;
        END IF;
        IF NEW.kind='ADMIT' THEN
          IF hold.revision<>1 OR hold.state<>'HELD' OR NEW.held_delta<>hold.amount OR
             NEW.expense_after+NEW.held_after>budget.cap OR EXISTS(
             SELECT 1 FROM sbam.expense_postings p JOIN sbam.expense_events e ON e.id=p.event_id
             WHERE e.financial_account_id=budget.financial_account_id AND e.currency=budget.currency
               AND NOT EXISTS(SELECT 1 FROM sbam.financial_budget_events applied
                 WHERE applied.budget_id=budget.id AND applied.posting_id=p.id))
          THEN RAISE EXCEPTION 'admission cap, current expenses or hold invalid'; END IF;
        ELSIF NEW.kind='CLAIM' THEN
          IF previous_hold.next_state<>'HELD' OR hold.state<>'CLAIMED' OR NEW.held_delta<>0
          THEN RAISE EXCEPTION 'claim must win before provider dispatch'; END IF;
        ELSIF NEW.kind='UNCERTAIN' THEN
          IF previous_hold.next_state<>'CLAIMED' OR hold.state<>'UNCERTAIN' OR NEW.held_delta<>0
          THEN RAISE EXCEPTION 'uncertain claim lineage mismatch'; END IF;
        ELSIF NEW.kind='CANCEL' THEN
          IF previous_hold.next_state<>'HELD' OR hold.state<>'RELEASED' OR
            NEW.held_delta<>-hold.amount
          THEN RAISE EXCEPTION 'claimed or unknown exposure cannot refund'; END IF;
        END IF;
      END IF;
      RETURN NEW;
    END $$""")
    op.execute("""CREATE FUNCTION sbam.check_financial_projection() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog AS $$
      DECLARE bid uuid; rid uuid; budget sbam.financial_budgets%ROWTYPE;
        latest sbam.financial_budget_events%ROWTYPE;
        hold sbam.financial_reservations%ROWTYPE; held_total numeric;
      BEGIN
      IF TG_TABLE_NAME='financial_budgets' THEN bid=NEW.id;
      ELSE bid=NEW.budget_id; END IF;
      SELECT * INTO budget FROM sbam.financial_budgets WHERE id=bid;
      SELECT * INTO latest FROM sbam.financial_budget_events WHERE budget_id=bid
        ORDER BY revision DESC LIMIT 1;
      IF FOUND THEN
        IF budget.revision<>latest.revision OR budget.held<>latest.held_after OR
           budget.net_expense<>latest.expense_after
        THEN RAISE EXCEPTION 'financial projection lacks retained latest event'; END IF;
      ELSIF budget.revision<>1 OR budget.held<>0 OR budget.net_expense<>0 THEN
        RAISE EXCEPTION 'financial projection lacks initial evidence';
      END IF;
      SELECT coalesce(sum(amount),0) INTO held_total FROM sbam.financial_reservations
        WHERE budget_id=bid AND state<>'RELEASED';
      IF budget.held<>held_total THEN RAISE EXCEPTION 'outstanding exposure must remain held'; END
        IF;
      IF TG_TABLE_NAME='financial_reservations' THEN
        SELECT * INTO hold FROM sbam.financial_reservations WHERE id=NEW.id;
        SELECT * INTO latest FROM sbam.financial_budget_events WHERE reservation_id=NEW.id
          ORDER BY reservation_revision DESC LIMIT 1;
        IF NOT FOUND OR latest.reservation_revision<>hold.revision OR latest.next_state<>hold.state
        THEN RAISE EXCEPTION 'reservation projection lacks retained latest event'; END IF;
      END IF;
      RETURN NULL;
    END $$""")
    for table, function in zip(RELATIONS, FUNCTIONS[:3], strict=True):
        op.execute(
            f"CREATE TRIGGER {table}_guard BEFORE INSERT OR UPDATE OR DELETE "
            f"ON sbam.{table} FOR EACH ROW EXECUTE FUNCTION sbam.{function}()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE "
            f"ON sbam.{table} FOR EACH STATEMENT EXECUTE FUNCTION sbam.{function}()"
        )
        op.execute(
            f"CREATE CONSTRAINT TRIGGER {table}_projection AFTER INSERT OR UPDATE "
            f"ON sbam.{table} DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
            "EXECUTE FUNCTION sbam.check_financial_projection()"
        )
    for function in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION sbam.{function}() FROM PUBLIC")


def downgrade() -> None:
    op.execute(
        "LOCK TABLE sbam.financial_budget_events,sbam.financial_reservations,"
        "sbam.financial_budgets IN ACCESS EXCLUSIVE MODE NOWAIT"
    )
    if op.get_bind().scalar(
        text("""SELECT EXISTS(SELECT 1 FROM sbam.financial_budgets)
      OR EXISTS(SELECT 1 FROM sbam.financial_reservations)
      OR EXISTS(SELECT 1 FROM sbam.financial_budget_events)""")
    ):
        raise RuntimeError("retained financial exposure; nonempty downgrade refused")
    for name in reversed(RELATIONS):
        op.drop_table(name, schema="sbam")
    for name in FUNCTIONS:
        op.execute(f"DROP FUNCTION sbam.{name}()")
