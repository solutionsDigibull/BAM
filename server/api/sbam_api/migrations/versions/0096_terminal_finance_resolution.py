"""Disabled terminal financial receipts and guarded resolution; no runtime grants."""

import re
from collections.abc import Sequence

from alembic import op
from sqlalchemy import Column, Uuid, text

revision: str = "0096_terminal_finance_resolution"
down_revision: str | Sequence[str] | None = "0099_derivative_lineage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RELATIONS = (
    "financial_verifier_enrollments",
    "financial_resolution_conflicts",
    "financial_terminal_resolutions",
    "financial_resolution_attempts",
    "financial_resolution_effects",
    "financial_resolution_outbox",
)
TABLES = (
    """
CREATE TABLE sbam.financial_verifier_enrollments (
	authority_id UUID NOT NULL,
	generation BIGINT NOT NULL,
	financial_account_id UUID NOT NULL,
	verifier_kind VARCHAR(128) NOT NULL,
	key_version VARCHAR(160) NOT NULL,
	can_bound BOOLEAN NOT NULL,
	can_terminal BOOLEAN NOT NULL,
	valid_from TIMESTAMP WITH TIME ZONE NOT NULL,
	valid_until TIMESTAMP WITH TIME ZONE NOT NULL,
	evidence_sha256 VARCHAR(71) NOT NULL,
	audit_id UUID NOT NULL,
	retired_at TIMESTAMP WITH TIME ZONE,
	retirement_audit_id UUID,
	CONSTRAINT pk_financial_verifier_enrollments PRIMARY KEY (authority_id, generation),
        CONSTRAINT ck_financial_verifier_enrollments_generation_interval_valid CHECK
      (generation>=1 AND valid_from<valid_until),
	CONSTRAINT ck_financial_verifier_enrollments_capability_required
      CHECK (can_bound OR can_terminal),
        CONSTRAINT ck_financial_verifier_enrollments_retirement_audit_pair CHECK ((retired_at
      IS NULL)=(retirement_audit_id IS NULL)),
        CONSTRAINT fk_financial_verifier_enrollments_financial_account_id__2e5e FOREIGN
      KEY(financial_account_id) REFERENCES sbam.financial_accounts (id) ON DELETE RESTRICT,
	CONSTRAINT uq_financial_verifier_enrollments_audit_id UNIQUE (audit_id),
        CONSTRAINT fk_financial_verifier_enrollments_audit_id_audit_log FOREIGN KEY(audit_id)
      REFERENCES sbam.audit_log (id) ON DELETE RESTRICT,
	CONSTRAINT uq_financial_verifier_enrollments_retirement_audit_id UNIQUE (retirement_audit_id),
        CONSTRAINT fk_financial_verifier_enrollments_retirement_audit_id_audit_log FOREIGN
      KEY(retirement_audit_id) REFERENCES sbam.audit_log (id) ON DELETE RESTRICT
)
""",
    """
CREATE UNIQUE INDEX uq_financial_verifier_active_authority ON
      sbam.financial_verifier_enrollments (financial_account_id, authority_id) WHERE
      retired_at IS NULL
""",
    """
CREATE TABLE sbam.financial_resolution_conflicts (
	id UUID NOT NULL,
	financial_account_id UUID NOT NULL,
	reservation_id UUID NOT NULL,
	operation_id UUID NOT NULL,
	existing_fingerprint VARCHAR(71) NOT NULL,
	claimed_fingerprint VARCHAR(71) NOT NULL,
	reason VARCHAR(64) NOT NULL,
	recorded_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_financial_resolution_conflicts PRIMARY KEY (id),
        CONSTRAINT uq_financial_resolution_conflicts_reservation_id_operat_be3f UNIQUE
      (reservation_id, operation_id, claimed_fingerprint, reason),
        CONSTRAINT fk_financial_resolution_conflicts_financial_account_id__1f56 FOREIGN
      KEY(financial_account_id) REFERENCES sbam.financial_accounts (id) ON DELETE RESTRICT,
        CONSTRAINT fk_financial_resolution_conflicts_reservation_id_financ_7a75 FOREIGN
      KEY(reservation_id) REFERENCES sbam.financial_reservations (id) ON DELETE RESTRICT
)
""",
    """
CREATE TABLE sbam.financial_terminal_resolutions (
	id UUID NOT NULL,
	financial_account_id UUID NOT NULL,
	budget_id UUID NOT NULL,
	reservation_id UUID NOT NULL,
	dispatch_id UUID NOT NULL,
	invocation_id UUID NOT NULL,
	expected_reservation_state VARCHAR(16) NOT NULL,
	dispatch_fingerprint VARCHAR(71) NOT NULL,
	expected_reservation_revision BIGINT NOT NULL,
	expected_budget_revision BIGINT NOT NULL,
	claim_id UUID NOT NULL,
	operation_id UUID NOT NULL,
	authority_id UUID NOT NULL,
	enrollment_generation BIGINT NOT NULL,
	key_version VARCHAR(160) NOT NULL,
	status VARCHAR(20) NOT NULL,
	actual_total NUMERIC(38, 12) NOT NULL,
	request_fingerprint VARCHAR(71) NOT NULL,
	terminal_fingerprint VARCHAR(71) NOT NULL,
	evidence_sha256 VARCHAR(71) NOT NULL,
	reconciliation_sha256 VARCHAR(71) NOT NULL,
	census_sha256 VARCHAR(71) NOT NULL,
	census_count BIGINT NOT NULL,
	verified_at TIMESTAMP WITH TIME ZONE NOT NULL,
	valid_until TIMESTAMP WITH TIME ZONE NOT NULL,
	recorded_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_financial_terminal_resolutions PRIMARY KEY (id),
        CONSTRAINT fk_terminal_resolution_enrollment FOREIGN KEY(authority_id,
      enrollment_generation) REFERENCES sbam.financial_verifier_enrollments (authority_id,
      generation) ON DELETE RESTRICT,
        CONSTRAINT uq_financial_terminal_resolutions_budget_id_operation_id UNIQUE (budget_id,
      operation_id),
        CONSTRAINT ck_financial_terminal_resolutions_captures_valid CHECK
      (expected_reservation_revision>=1 AND expected_budget_revision>=1 AND census_count
      BETWEEN 1 AND 100 AND expected_reservation_state IN ('CLAIMED','UNCERTAIN')),
        CONSTRAINT ck_financial_terminal_resolutions_explicit_final_status CHECK
      ((status='FINALIZED' AND actual_total<>0) OR (status='VERIFIED_ZERO' AND
      actual_total=0)),
        CONSTRAINT ck_financial_terminal_resolutions_receipt_clock_valid CHECK
      (verified_at<valid_until AND recorded_at>=verified_at AND recorded_at<valid_until),
        CONSTRAINT fk_financial_terminal_resolutions_financial_account_id__bedb FOREIGN
      KEY(financial_account_id) REFERENCES sbam.financial_accounts (id) ON DELETE RESTRICT,
        CONSTRAINT fk_financial_terminal_resolutions_budget_id_financial_budgets FOREIGN
      KEY(budget_id) REFERENCES sbam.financial_budgets (id) ON DELETE RESTRICT,
	CONSTRAINT uq_financial_terminal_resolutions_reservation_id UNIQUE (reservation_id),
        CONSTRAINT fk_financial_terminal_resolutions_reservation_id_financ_a24a FOREIGN
      KEY(reservation_id) REFERENCES sbam.financial_reservations (id) ON DELETE RESTRICT,
	CONSTRAINT uq_financial_terminal_resolutions_dispatch_id UNIQUE (dispatch_id),
        CONSTRAINT fk_financial_terminal_resolutions_dispatch_id_dispatch__f0e0 FOREIGN
      KEY(dispatch_id) REFERENCES sbam.dispatch_price_bindings (attempt_id) ON DELETE
      RESTRICT,
        CONSTRAINT fk_financial_terminal_resolutions_invocation_id_admissi_9cc1 FOREIGN
      KEY(invocation_id) REFERENCES sbam.admission_invocations (id) ON DELETE RESTRICT
)
""",
    """
CREATE TABLE sbam.financial_resolution_attempts (
	resolution_id UUID NOT NULL,
	attempt_id UUID NOT NULL,
	ordinal BIGINT NOT NULL,
	attempt_revision BIGINT NOT NULL,
	request_sha256 VARCHAR(71) NOT NULL,
	reservation_id UUID,
	reservation_revision BIGINT,
	claim_id UUID,
	closure VARCHAR(20) NOT NULL,
	reconciliation_sha256 VARCHAR(71) NOT NULL,
	CONSTRAINT pk_financial_resolution_attempts PRIMARY KEY (resolution_id, attempt_id),
	CONSTRAINT uq_financial_resolution_attempts_resolution_id_ordinal
      UNIQUE (resolution_id, ordinal),
        CONSTRAINT ck_financial_resolution_attempts_captures_positive CHECK (ordinal BETWEEN 1
      AND 100 AND attempt_revision BETWEEN 1 AND 9007199254740991 AND (reservation_revision IS
      NULL OR reservation_revision BETWEEN 1 AND 9007199254740991)),
        CONSTRAINT ck_financial_resolution_attempts_reservation_pair CHECK ((reservation_id IS
      NULL)=(reservation_revision IS NULL)),
        CONSTRAINT ck_financial_resolution_attempts_closure_claim_valid CHECK ((closure IN
      ('VERIFIED_FINAL','VERIFIED_ZERO') AND claim_id IS NOT NULL AND reservation_id IS NOT
      NULL) OR (closure='VERIFIED_UNSENT' AND claim_id IS NULL)),
        CONSTRAINT fk_financial_resolution_attempts_resolution_id_financia_6d0f FOREIGN
      KEY(resolution_id) REFERENCES sbam.financial_terminal_resolutions (id) ON DELETE
      RESTRICT,
        CONSTRAINT fk_financial_resolution_attempts_attempt_id_admission_attempts FOREIGN
      KEY(attempt_id) REFERENCES sbam.admission_attempts (id) ON DELETE RESTRICT,
        CONSTRAINT fk_financial_resolution_attempts_reservation_id_financi_fa7e FOREIGN
      KEY(reservation_id) REFERENCES sbam.financial_reservations (id) ON DELETE RESTRICT
)
""",
    """
CREATE TABLE sbam.financial_resolution_effects (
	resolution_id UUID NOT NULL,
	economic_event_id UUID NOT NULL,
	posting_id UUID NOT NULL,
	sequence BIGINT NOT NULL,
	statement_fingerprint VARCHAR(71) NOT NULL,
	target_amount NUMERIC(28, 12) NOT NULL,
	CONSTRAINT pk_financial_resolution_effects PRIMARY KEY (resolution_id, economic_event_id),
        CONSTRAINT uq_financial_resolution_effects_resolution_id_posting_id UNIQUE
      (resolution_id, posting_id),
	CONSTRAINT ck_financial_resolution_effects_sequence_positive CHECK (sequence>=1),
        CONSTRAINT fk_financial_resolution_effects_resolution_id_financial_606e FOREIGN
      KEY(resolution_id) REFERENCES sbam.financial_terminal_resolutions (id) ON DELETE
      RESTRICT,
        CONSTRAINT fk_financial_resolution_effects_economic_event_id_expen_f216 FOREIGN
      KEY(economic_event_id) REFERENCES sbam.expense_events (id) ON DELETE RESTRICT,
        CONSTRAINT fk_financial_resolution_effects_posting_id_expense_postings FOREIGN
      KEY(posting_id) REFERENCES sbam.expense_postings (id) ON DELETE RESTRICT
)
""",
    """
CREATE TABLE sbam.financial_resolution_outbox (
	id UUID NOT NULL,
	resolution_id UUID,
	conflict_id UUID,
	kind VARCHAR(40) NOT NULL,
	recorded_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_financial_resolution_outbox PRIMARY KEY (id),
	CONSTRAINT uq_financial_resolution_outbox_resolution_id_kind UNIQUE (resolution_id, kind),
	CONSTRAINT uq_financial_resolution_outbox_conflict_id_kind UNIQUE (conflict_id, kind),
        CONSTRAINT ck_financial_resolution_outbox_source_kind_valid CHECK ((resolution_id IS
      NOT NULL AND conflict_id IS NULL AND kind='FINANCIAL_RESOLVED') OR (resolution_id IS
      NULL AND conflict_id IS NOT NULL AND kind='FINANCIAL_RESOLUTION_QUARANTINED')),
        CONSTRAINT fk_financial_resolution_outbox_resolution_id_financial__00de FOREIGN
      KEY(resolution_id) REFERENCES sbam.financial_terminal_resolutions (id) ON DELETE
      RESTRICT,
        CONSTRAINT fk_financial_resolution_outbox_conflict_id_financial_re_47d4 FOREIGN
      KEY(conflict_id) REFERENCES sbam.financial_resolution_conflicts (id) ON DELETE RESTRICT
)
""",
)
OLD_FUNCTIONS = {
    "guard_financial_reservation": """
CREATE OR REPLACE FUNCTION sbam.guard_financial_reservation() RETURNS trigger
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
    END $$""",
    "guard_financial_event": """
CREATE OR REPLACE FUNCTION sbam.guard_financial_event() RETURNS trigger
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
             WHERE e.financial_account_id=budget.financial_account_id AND
      e.currency=budget.currency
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
    END $$""",
    "check_financial_projection": """
CREATE OR REPLACE FUNCTION sbam.check_financial_projection() RETURNS trigger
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
        IF NOT FOUND OR latest.reservation_revision<>hold.revision OR
      latest.next_state<>hold.state
        THEN RAISE EXCEPTION 'reservation projection lacks retained latest event'; END IF;
      END IF;
      RETURN NULL;
    END $$""",
    "guard_admission_foundation": """
CREATE OR REPLACE FUNCTION sbam.guard_admission_foundation() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog AS $$
      DECLARE inv sbam.admission_invocations%ROWTYPE;
        att sbam.admission_attempts%ROWTYPE; mode_row sbam.account_admission_modes%ROWTYPE;
        fin sbam.financial_reservations%ROWTYPE;
        dispatch sbam.dispatch_price_bindings%ROWTYPE; item record;
      BEGIN
      IF TG_OP IN ('DELETE','TRUNCATE') THEN
        RAISE EXCEPTION 'admission identity and exposure retained'; END IF;
      FOR item IN SELECT key,value FROM jsonb_each_text(to_jsonb(NEW)) LOOP
        IF (item.key LIKE '%sha256' OR item.key='fingerprint') AND item.value IS NOT NULL
          AND item.value !~ '^sha256:[0-9a-f]{64}$' THEN
          RAISE EXCEPTION 'invalid admission evidence digest'; END IF;
        IF right(item.key,3)='_at' AND item.value IS NOT NULL
          AND NOT isfinite(item.value::timestamptz) THEN
          RAISE EXCEPTION 'finite admission lifecycle clock required'; END IF;
      END LOOP;
      IF TG_TABLE_NAME='account_admission_modes' THEN
        IF NOT EXISTS(SELECT 1 FROM sbam.audit_log a WHERE a.id=NEW.audit_id
          AND a.tenant_id IS NULL AND a.entity_type='account_admission_modes'
          AND a.entity_id=NEW.financial_account_id::text AND a.action='ADMISSION_MODE_CHANGED')
        THEN RAISE EXCEPTION 'mode requires retained exact operator audit'; END IF;
        IF TG_OP='UPDATE' AND (NEW.financial_account_id<>OLD.financial_account_id
          OR NEW.created_at<>OLD.created_at OR NEW.generation<>OLD.generation+1
          OR NEW.audit_id=OLD.audit_id OR NEW.changed_at<OLD.changed_at) THEN
          RAISE EXCEPTION 'mode generation must advance without rewriting identity'; END IF;
        RETURN NEW;
      END IF;
      IF NEW.id='00000000-0000-0000-0000-000000000000'::uuid OR NEW.deleted_at IS NOT NULL THEN
        RAISE EXCEPTION 'admission evidence cannot be a zero or deleted identity'; END IF;
      IF TG_TABLE_NAME IN ('admission_policy_snapshots','admission_invocations') THEN
        IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'admission snapshot identity immutable'; END IF;
      END IF;
      IF TG_TABLE_NAME='admission_policy_snapshots' THEN
        IF jsonb_typeof(NEW.policy_document) IS DISTINCT FROM 'object'
          OR NEW.policy_document->>'format' IS DISTINCT FROM 'bam.admission-policy-snapshot/v1'
          OR NEW.policy_document->>'tenant_id' IS DISTINCT FROM NEW.tenant_id::text
          OR NEW.policy_document->>'project_id' IS DISTINCT FROM NEW.project_id::text
          OR NEW.policy_document->'cap_source'->>'version' IS DISTINCT FROM
      NEW.cap_source_version::text
          OR NEW.policy_document->'cap_source'->>'id' IS DISTINCT FROM NEW.cap_source_id::text
          OR NEW.policy_document->'cap_source'->>'token_definition' IS DISTINCT FROM
            'sha256:398b9ed08d2cdb1d7e8dc84d87b64ba126c68fcbf7fbf81a3fe7570297d0d7ff'
          OR jsonb_typeof(NEW.policy_document->'caps') IS DISTINCT FROM 'object'
          OR jsonb_typeof(NEW.policy_document->'monetary') IS DISTINCT FROM 'object'
          OR NOT isfinite(NEW.captured_at)
        THEN RAISE EXCEPTION 'exact cap values/source snapshot required'; END IF;
        RETURN NEW;
      END IF;
      IF TG_TABLE_NAME='admission_invocations' THEN
        SELECT * INTO mode_row FROM sbam.account_admission_modes
          WHERE financial_account_id=NEW.financial_account_id;
        IF NOT FOUND OR mode_row.mode<>NEW.backend OR mode_row.generation<>NEW.mode_generation
          OR length(NEW.call_slot)=0 THEN
          RAISE EXCEPTION 'invocation requires current explicit backend enrollment'; END IF;
        RETURN NEW;
      END IF;
      IF TG_TABLE_NAME='admission_attempts' THEN
        SELECT * INTO inv FROM sbam.admission_invocations WHERE id=NEW.invocation_id;
        IF NOT FOUND THEN RAISE EXCEPTION 'original invocation missing'; END IF;
        IF TG_OP='INSERT' OR NEW.state IN ('ADMITTED','CLAIMED') THEN
          SELECT * INTO mode_row FROM sbam.account_admission_modes
            WHERE financial_account_id=inv.financial_account_id;
          IF NOT FOUND OR mode_row.mode<>inv.backend OR mode_row.generation<>inv.mode_generation
          THEN RAISE EXCEPTION 'stale invocation backend cannot dispatch'; END IF;
        END IF;
        IF (inv.backend='LEGACY' AND (NEW.dispatch_id IS NOT NULL
              OR NEW.financial_reservation_id IS NOT NULL)) OR
           (inv.backend='FINANCIAL' AND NEW.dispatch_id IS DISTINCT FROM NEW.id)
        THEN RAISE EXCEPTION 'one immutable backend/dispatch identity required'; END IF;
        IF inv.backend='FINANCIAL' THEN
          SELECT * INTO dispatch FROM sbam.dispatch_price_bindings WHERE attempt_id=NEW.id;
          IF NOT FOUND OR dispatch.tenant_id IS DISTINCT FROM NEW.tenant_id
             OR dispatch.financial_account_id<>inv.financial_account_id THEN
            RAISE EXCEPTION 'prepared dispatch scope/account mismatch'; END IF;
        END IF;
        IF (NEW.admitted_at IS NOT NULL AND NEW.admitted_at<NEW.prepared_at)
          OR (NEW.claimed_at IS NOT NULL AND (NEW.admitted_at IS NULL
            OR NEW.claimed_at<NEW.admitted_at))
          OR (NEW.observed_at IS NOT NULL AND (NEW.claimed_at IS NULL
            OR NEW.observed_at<NEW.claimed_at))
          OR NEW.changed_at<NEW.prepared_at
          OR (NEW.state IN ('ADMITTED','CLAIMED','UNCERTAIN','OBSERVED')
            AND NEW.admitted_at IS NULL)
          OR (NEW.state IN ('CLAIMED','UNCERTAIN','OBSERVED') AND NEW.claimed_at IS NULL)
          OR (NEW.state='OBSERVED' AND NEW.observed_at IS NULL)
          OR (NEW.admitted_at IS NOT NULL AND NEW.admitted_at>NEW.changed_at)
          OR (NEW.claimed_at IS NOT NULL AND NEW.claimed_at>NEW.changed_at)
          OR (NEW.observed_at IS NOT NULL AND NEW.observed_at>NEW.changed_at)
        THEN RAISE EXCEPTION 'invalid attempt lifecycle anchors'; END IF;
        IF TG_OP='INSERT' THEN
          IF NEW.state<>'PREPARED' OR NEW.transition_version<>1 OR NEW.claim_id IS NOT NULL
            OR NEW.admitted_at IS NOT NULL OR NEW.claimed_at IS NOT NULL OR NEW.observed_at IS NOT
      NULL
            OR NEW.financial_reservation_id IS NOT NULL OR NEW.changed_at<>NEW.prepared_at
          THEN RAISE EXCEPTION 'invalid initial attempt'; END IF;
        ELSE
          IF NEW.transition_version<>OLD.transition_version+1 OR NEW.changed_at<OLD.changed_at
            OR
      (to_jsonb(NEW)-ARRAY['state','transition_version','claim_id','financial_reservation_id',
                'admitted_at','claimed_at','observed_at','changed_at','updated_at','row_version'])
              IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','transition_version','claim_id',
                'financial_reservation_id','admitted_at','claimed_at','observed_at','changed_at',
                'updated_at','row_version'])
            OR NOT ((OLD.state='PREPARED' AND NEW.state IN ('ADMITTED','REFUSED','CANCELLED'))
              OR (OLD.state='ADMITTED' AND NEW.state IN ('CLAIMED','CANCELLED'))
              OR (OLD.state='CLAIMED' AND NEW.state IN ('OBSERVED','UNCERTAIN'))
              OR (OLD.state='UNCERTAIN' AND NEW.state='OBSERVED'))
            OR (OLD.claim_id IS NOT NULL AND NEW.claim_id IS DISTINCT FROM OLD.claim_id)
            OR (OLD.admitted_at IS NOT NULL AND NEW.admitted_at IS DISTINCT FROM OLD.admitted_at)
            OR (OLD.claimed_at IS NOT NULL AND NEW.claimed_at IS DISTINCT FROM OLD.claimed_at)
            OR (OLD.observed_at IS NOT NULL AND NEW.observed_at IS DISTINCT FROM OLD.observed_at)
            OR (OLD.financial_reservation_id IS NOT NULL
              AND NEW.financial_reservation_id IS DISTINCT FROM OLD.financial_reservation_id)
          THEN RAISE EXCEPTION 'attempt identity/state/claim history retained'; END IF;
        END IF;
        IF inv.backend='FINANCIAL' AND NEW.state IN ('ADMITTED','CLAIMED') THEN
          SELECT * INTO fin FROM sbam.financial_reservations WHERE
      id=NEW.financial_reservation_id;
          IF NOT FOUND OR fin.dispatch_id<>NEW.id OR fin.tenant_id IS DISTINCT FROM NEW.tenant_id
             OR (NEW.state='ADMITTED' AND fin.state<>'HELD')
             OR (NEW.state='CLAIMED' AND (fin.state<>'CLAIMED' OR fin.claim_id<>NEW.claim_id))
          THEN RAISE EXCEPTION 'exact retained financial admission/claim required'; END IF;
        END IF;
        RETURN NEW;
      END IF;
      IF TG_TABLE_NAME='scoped_quota_reservations' THEN
        SELECT * INTO att FROM sbam.admission_attempts WHERE id=NEW.attempt_id;
        IF NEW.reserved::text IN ('NaN','Infinity','-Infinity')
          OR NEW.held::text IN ('NaN','Infinity','-Infinity')
          OR NEW.consumed::text IN ('NaN','Infinity','-Infinity') THEN
          RAISE EXCEPTION 'finite quota quantities required'; END IF;
        IF NOT FOUND OR att.policy_snapshot_id<>NEW.policy_snapshot_id OR
           NEW.scope_key !~ '^sha256:[0-9a-f]{64}$' OR
           NEW.scope_kind NOT IN ('TOKEN_WORKFLOW','TOKEN_SUB_SKILL','TOKEN_KNOWLEDGE',
'LEGACY_ESTIMATED_USD_TENANT','LEGACY_ESTIMATED_USD_PROJECT','LEGACY_ESTIMATED_USD_BUILD')
           OR (NEW.scope_kind LIKE 'TOKEN_%' AND (NEW.unit<>'TOKEN'
             OR NEW.reserved<>trunc(NEW.reserved) OR NEW.held<>trunc(NEW.held)
             OR NEW.consumed<>trunc(NEW.consumed)))
           OR (NEW.scope_kind LIKE 'LEGACY_%' AND NEW.unit<>'USD')
        THEN RAISE EXCEPTION 'exact quota source/unit/scope required'; END IF;
        IF TG_OP='INSERT' THEN
          IF NEW.state<>'HELD' OR NEW.transition_version<>1 OR NEW.held<>NEW.reserved
            OR NEW.consumed<>0 OR NEW.claim_id IS NOT NULL OR NEW.resolution_sha256 IS NOT NULL
            OR att.state NOT IN ('PREPARED','ADMITTED') THEN
            RAISE EXCEPTION 'invalid initial scoped quota hold'; END IF;
        ELSE
          IF NEW.transition_version<>OLD.transition_version+1 OR NEW.held>NEW.reserved
            OR (to_jsonb(NEW)-ARRAY['held','consumed','state','transition_version','claim_id',
              'resolution_sha256','updated_at','row_version']) IS DISTINCT FROM
              (to_jsonb(OLD)-ARRAY['held','consumed','state','transition_version','claim_id',
              'resolution_sha256','updated_at','row_version'])
            OR NOT ((OLD.state='HELD' AND NEW.state IN ('CLAIMED','RELEASED'))
              OR (OLD.state='CLAIMED' AND NEW.state IN ('CLAIMED','UNCERTAIN','RESOLVED'))
              OR (OLD.state='UNCERTAIN' AND NEW.state IN ('UNCERTAIN','RESOLVED')))
            OR (OLD.claim_id IS NOT NULL AND NEW.claim_id IS DISTINCT FROM OLD.claim_id)
            OR (NEW.state IN ('CLAIMED','UNCERTAIN') AND (NEW.claim_id IS NULL
              OR att.claim_id IS DISTINCT FROM NEW.claim_id
              OR att.state NOT IN ('CLAIMED','UNCERTAIN','OBSERVED')))
            OR (NEW.state IN ('CLAIMED','UNCERTAIN') AND NEW.held<>OLD.held)
            OR (NEW.state IN ('RESOLVED','RELEASED') AND NEW.held<>0)
            OR (NEW.state='RESOLVED' AND NEW.resolution_sha256 IS NULL)
          THEN RAISE EXCEPTION 'quota identity and uncertain exposure retained'; END IF;
        END IF;
        RETURN NEW;
      END IF;
      RAISE EXCEPTION 'unrecognized admission relation';
    END $$""",
}
NEW_FUNCTIONS = (
    """
CREATE OR REPLACE FUNCTION sbam.guard_financial_reservation() RETURNS trigger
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
               (OLD.state='CLAIMED' AND NEW.state='UNCERTAIN' AND NEW.claim_id=OLD.claim_id) OR
               (OLD.state IN ('CLAIMED','UNCERTAIN') AND NEW.state='RESOLVED'
                 AND NEW.claim_id=OLD.claim_id AND EXISTS(
                   SELECT 1 FROM sbam.financial_terminal_resolutions r
                   WHERE r.reservation_id=OLD.id AND r.claim_id=OLD.claim_id
                     AND r.expected_reservation_revision=OLD.revision
                     AND r.expected_reservation_state=OLD.state)))
        THEN RAISE EXCEPTION 'invalid exposure transition; unknown liability retained'; END IF;
      END IF;
      RETURN NEW;
    END $$""",
    """
CREATE OR REPLACE FUNCTION sbam.guard_financial_event() RETURNS trigger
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
             WHERE e.financial_account_id=budget.financial_account_id AND
      e.currency=budget.currency
               AND NOT EXISTS(SELECT 1 FROM sbam.financial_budget_events applied
                 WHERE applied.budget_id=budget.id AND applied.posting_id=p.id))
          THEN RAISE EXCEPTION 'admission cap, current expenses or hold invalid'; END IF;
        ELSIF NEW.kind='CLAIM' THEN
          IF previous_hold.next_state<>'HELD' OR hold.state<>'CLAIMED' OR NEW.held_delta<>0
          THEN RAISE EXCEPTION 'claim must win before provider dispatch'; END IF;
        ELSIF NEW.kind='UNCERTAIN' THEN
          IF previous_hold.next_state<>'CLAIMED' OR hold.state<>'UNCERTAIN' OR NEW.held_delta<>0
          THEN RAISE EXCEPTION 'uncertain claim lineage mismatch'; END IF;
        ELSIF NEW.kind='RESOLVE' THEN
          IF previous_hold.next_state NOT IN ('CLAIMED','UNCERTAIN') OR hold.state<>'RESOLVED'
            OR NEW.held_delta<>-hold.amount OR NEW.expense_delta<>0
            OR NOT EXISTS(SELECT 1 FROM sbam.financial_terminal_resolutions r
              WHERE r.id=NEW.resolution_id AND r.reservation_id=hold.id
                AND r.claim_id=hold.claim_id AND r.expected_reservation_revision+1=hold.revision
                AND r.expected_budget_revision+1=NEW.revision AND r.budget_id=budget.id
                AND r.operation_id=NEW.operation_id AND r.terminal_fingerprint=NEW.fingerprint)
          THEN RAISE EXCEPTION 'terminal receipt and original claim required'; END IF;
        ELSIF NEW.kind='CANCEL' THEN
          IF previous_hold.next_state<>'HELD' OR hold.state<>'RELEASED' OR
            NEW.held_delta<>-hold.amount
          THEN RAISE EXCEPTION 'claimed or unknown exposure cannot refund'; END IF;
        END IF;
      END IF;
      RETURN NEW;
    END $$""",
    """
CREATE OR REPLACE FUNCTION sbam.check_financial_projection() RETURNS trigger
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
        WHERE budget_id=bid AND state NOT IN ('RELEASED','RESOLVED');
      IF budget.held<>held_total THEN RAISE EXCEPTION 'outstanding exposure must remain held'; END
        IF;
      IF TG_TABLE_NAME='financial_reservations' THEN
        SELECT * INTO hold FROM sbam.financial_reservations WHERE id=NEW.id;
        SELECT * INTO latest FROM sbam.financial_budget_events WHERE reservation_id=NEW.id
          ORDER BY reservation_revision DESC LIMIT 1;
        IF NOT FOUND OR latest.reservation_revision<>hold.revision OR
      latest.next_state<>hold.state
        THEN RAISE EXCEPTION 'reservation projection lacks retained latest event'; END IF;
      END IF;
      RETURN NULL;
    END $$""",
    """
CREATE OR REPLACE FUNCTION sbam.guard_admission_foundation() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog AS $$
      DECLARE inv sbam.admission_invocations%ROWTYPE;
        att sbam.admission_attempts%ROWTYPE; mode_row sbam.account_admission_modes%ROWTYPE;
        fin sbam.financial_reservations%ROWTYPE;
        dispatch sbam.dispatch_price_bindings%ROWTYPE; item record;
      BEGIN
      IF TG_OP IN ('DELETE','TRUNCATE') THEN
        RAISE EXCEPTION 'admission identity and exposure retained'; END IF;
      FOR item IN SELECT key,value FROM jsonb_each_text(to_jsonb(NEW)) LOOP
        IF (item.key LIKE '%sha256' OR item.key='fingerprint') AND item.value IS NOT NULL
          AND item.value !~ '^sha256:[0-9a-f]{64}$' THEN
          RAISE EXCEPTION 'invalid admission evidence digest'; END IF;
        IF right(item.key,3)='_at' AND item.value IS NOT NULL
          AND NOT isfinite(item.value::timestamptz) THEN
          RAISE EXCEPTION 'finite admission lifecycle clock required'; END IF;
      END LOOP;
      IF TG_TABLE_NAME='account_admission_modes' THEN
        IF NOT EXISTS(SELECT 1 FROM sbam.audit_log a WHERE a.id=NEW.audit_id
          AND a.tenant_id IS NULL AND a.entity_type='account_admission_modes'
          AND a.entity_id=NEW.financial_account_id::text AND a.action='ADMISSION_MODE_CHANGED')
        THEN RAISE EXCEPTION 'mode requires retained exact operator audit'; END IF;
        IF TG_OP='UPDATE' AND (NEW.financial_account_id<>OLD.financial_account_id
          OR NEW.created_at<>OLD.created_at OR NEW.generation<>OLD.generation+1
          OR NEW.audit_id=OLD.audit_id OR NEW.changed_at<OLD.changed_at) THEN
          RAISE EXCEPTION 'mode generation must advance without rewriting identity'; END IF;
        RETURN NEW;
      END IF;
      IF NEW.id='00000000-0000-0000-0000-000000000000'::uuid OR NEW.deleted_at IS NOT NULL THEN
        RAISE EXCEPTION 'admission evidence cannot be a zero or deleted identity'; END IF;
      IF TG_TABLE_NAME IN ('admission_policy_snapshots','admission_invocations') THEN
        IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'admission snapshot identity immutable'; END IF;
      END IF;
      IF TG_TABLE_NAME='admission_policy_snapshots' THEN
        IF jsonb_typeof(NEW.policy_document) IS DISTINCT FROM 'object'
          OR NEW.policy_document->>'format' IS DISTINCT FROM 'bam.admission-policy-snapshot/v1'
          OR NEW.policy_document->>'tenant_id' IS DISTINCT FROM NEW.tenant_id::text
          OR NEW.policy_document->>'project_id' IS DISTINCT FROM NEW.project_id::text
          OR NEW.policy_document->'cap_source'->>'version' IS DISTINCT FROM
      NEW.cap_source_version::text
          OR NEW.policy_document->'cap_source'->>'id' IS DISTINCT FROM NEW.cap_source_id::text
          OR NEW.policy_document->'cap_source'->>'token_definition' IS DISTINCT FROM
            'sha256:398b9ed08d2cdb1d7e8dc84d87b64ba126c68fcbf7fbf81a3fe7570297d0d7ff'
          OR jsonb_typeof(NEW.policy_document->'caps') IS DISTINCT FROM 'object'
          OR jsonb_typeof(NEW.policy_document->'monetary') IS DISTINCT FROM 'object'
          OR NOT isfinite(NEW.captured_at)
        THEN RAISE EXCEPTION 'exact cap values/source snapshot required'; END IF;
        RETURN NEW;
      END IF;
      IF TG_TABLE_NAME='admission_invocations' THEN
        SELECT * INTO mode_row FROM sbam.account_admission_modes
          WHERE financial_account_id=NEW.financial_account_id;
        IF NOT FOUND OR mode_row.mode<>NEW.backend OR mode_row.generation<>NEW.mode_generation
          OR length(NEW.call_slot)=0 THEN
          RAISE EXCEPTION 'invocation requires current explicit backend enrollment'; END IF;
        RETURN NEW;
      END IF;
      IF TG_TABLE_NAME='admission_attempts' THEN
        SELECT * INTO inv FROM sbam.admission_invocations WHERE id=NEW.invocation_id;
        PERFORM 1 FROM sbam.financial_accounts WHERE id=inv.financial_account_id FOR UPDATE;
        IF NOT FOUND THEN RAISE EXCEPTION 'original account guard missing'; END IF;
        IF NOT FOUND THEN RAISE EXCEPTION 'original invocation missing'; END IF;
        IF TG_OP='INSERT' OR NEW.state IN ('ADMITTED','CLAIMED') THEN
          SELECT * INTO mode_row FROM sbam.account_admission_modes
            WHERE financial_account_id=inv.financial_account_id;
          IF NOT FOUND OR mode_row.mode<>inv.backend OR mode_row.generation<>inv.mode_generation
          THEN RAISE EXCEPTION 'stale invocation backend cannot dispatch'; END IF;
        END IF;
        IF (inv.backend='LEGACY' AND (NEW.dispatch_id IS NOT NULL
              OR NEW.financial_reservation_id IS NOT NULL)) OR
           (inv.backend='FINANCIAL' AND NEW.dispatch_id IS DISTINCT FROM NEW.id)
        THEN RAISE EXCEPTION 'one immutable backend/dispatch identity required'; END IF;
        IF inv.backend='FINANCIAL' THEN
          SELECT * INTO dispatch FROM sbam.dispatch_price_bindings WHERE attempt_id=NEW.id;
          IF NOT FOUND OR dispatch.tenant_id IS DISTINCT FROM NEW.tenant_id
             OR dispatch.financial_account_id<>inv.financial_account_id THEN
            RAISE EXCEPTION 'prepared dispatch scope/account mismatch'; END IF;
        END IF;
        IF (NEW.admitted_at IS NOT NULL AND NEW.admitted_at<NEW.prepared_at)
          OR (NEW.claimed_at IS NOT NULL AND (NEW.admitted_at IS NULL
            OR NEW.claimed_at<NEW.admitted_at))
          OR (NEW.observed_at IS NOT NULL AND (NEW.claimed_at IS NULL
            OR NEW.observed_at<NEW.claimed_at))
          OR NEW.changed_at<NEW.prepared_at
          OR (NEW.state IN ('ADMITTED','CLAIMED','UNCERTAIN','OBSERVED')
            AND NEW.admitted_at IS NULL)
          OR (NEW.state IN ('CLAIMED','UNCERTAIN','OBSERVED') AND NEW.claimed_at IS NULL)
          OR (NEW.state='OBSERVED' AND NEW.observed_at IS NULL)
          OR (NEW.admitted_at IS NOT NULL AND NEW.admitted_at>NEW.changed_at)
          OR (NEW.claimed_at IS NOT NULL AND NEW.claimed_at>NEW.changed_at)
          OR (NEW.observed_at IS NOT NULL AND NEW.observed_at>NEW.changed_at)
        THEN RAISE EXCEPTION 'invalid attempt lifecycle anchors'; END IF;
        IF TG_OP='INSERT' THEN
          IF NEW.state<>'PREPARED' OR NEW.transition_version<>1 OR NEW.claim_id IS NOT NULL
            OR NEW.admitted_at IS NOT NULL OR NEW.claimed_at IS NOT NULL OR NEW.observed_at IS NOT
      NULL
            OR NEW.financial_reservation_id IS NOT NULL OR NEW.changed_at<>NEW.prepared_at
          THEN RAISE EXCEPTION 'invalid initial attempt'; END IF;
        ELSE
          IF NEW.transition_version<>OLD.transition_version+1 OR NEW.changed_at<OLD.changed_at
            OR
      (to_jsonb(NEW)-ARRAY['state','transition_version','claim_id','financial_reservation_id',
                'admitted_at','claimed_at','observed_at','changed_at','updated_at','row_version'])
              IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','transition_version','claim_id',
                'financial_reservation_id','admitted_at','claimed_at','observed_at','changed_at',
                'updated_at','row_version'])
            OR NOT ((OLD.state='PREPARED' AND NEW.state IN ('ADMITTED','REFUSED','CANCELLED'))
              OR (OLD.state='ADMITTED' AND NEW.state IN ('CLAIMED','CANCELLED'))
              OR (OLD.state='CLAIMED' AND NEW.state IN ('OBSERVED','UNCERTAIN'))
              OR (OLD.state='UNCERTAIN' AND NEW.state='OBSERVED'))
            OR (OLD.claim_id IS NOT NULL AND NEW.claim_id IS DISTINCT FROM OLD.claim_id)
            OR (OLD.admitted_at IS NOT NULL AND NEW.admitted_at IS DISTINCT FROM OLD.admitted_at)
            OR (OLD.claimed_at IS NOT NULL AND NEW.claimed_at IS DISTINCT FROM OLD.claimed_at)
            OR (OLD.observed_at IS NOT NULL AND NEW.observed_at IS DISTINCT FROM OLD.observed_at)
            OR (OLD.financial_reservation_id IS NOT NULL
              AND NEW.financial_reservation_id IS DISTINCT FROM OLD.financial_reservation_id)
          THEN RAISE EXCEPTION 'attempt identity/state/claim history retained'; END IF;
        END IF;
        IF inv.backend='FINANCIAL' AND NEW.state IN ('ADMITTED','CLAIMED') THEN
          SELECT * INTO fin FROM sbam.financial_reservations WHERE
      id=NEW.financial_reservation_id;
          IF NOT FOUND OR fin.dispatch_id<>NEW.id OR fin.tenant_id IS DISTINCT FROM NEW.tenant_id
             OR (NEW.state='ADMITTED' AND fin.state<>'HELD')
             OR (NEW.state='CLAIMED' AND (fin.state<>'CLAIMED' OR fin.claim_id<>NEW.claim_id))
          THEN RAISE EXCEPTION 'exact retained financial admission/claim required'; END IF;
        END IF;
        RETURN NEW;
      END IF;
      IF TG_TABLE_NAME='scoped_quota_reservations' THEN
        SELECT * INTO att FROM sbam.admission_attempts WHERE id=NEW.attempt_id;
        IF NEW.reserved::text IN ('NaN','Infinity','-Infinity')
          OR NEW.held::text IN ('NaN','Infinity','-Infinity')
          OR NEW.consumed::text IN ('NaN','Infinity','-Infinity') THEN
          RAISE EXCEPTION 'finite quota quantities required'; END IF;
        IF NOT FOUND OR att.policy_snapshot_id<>NEW.policy_snapshot_id OR
           NEW.scope_key !~ '^sha256:[0-9a-f]{64}$' OR
           NEW.scope_kind NOT IN ('TOKEN_WORKFLOW','TOKEN_SUB_SKILL','TOKEN_KNOWLEDGE',
'LEGACY_ESTIMATED_USD_TENANT','LEGACY_ESTIMATED_USD_PROJECT','LEGACY_ESTIMATED_USD_BUILD')
           OR (NEW.scope_kind LIKE 'TOKEN_%' AND (NEW.unit<>'TOKEN'
             OR NEW.reserved<>trunc(NEW.reserved) OR NEW.held<>trunc(NEW.held)
             OR NEW.consumed<>trunc(NEW.consumed)))
           OR (NEW.scope_kind LIKE 'LEGACY_%' AND NEW.unit<>'USD')
        THEN RAISE EXCEPTION 'exact quota source/unit/scope required'; END IF;
        IF TG_OP='INSERT' THEN
          IF NEW.state<>'HELD' OR NEW.transition_version<>1 OR NEW.held<>NEW.reserved
            OR NEW.consumed<>0 OR NEW.claim_id IS NOT NULL OR NEW.resolution_sha256 IS NOT NULL
            OR att.state NOT IN ('PREPARED','ADMITTED') THEN
            RAISE EXCEPTION 'invalid initial scoped quota hold'; END IF;
        ELSE
          IF NEW.transition_version<>OLD.transition_version+1 OR NEW.held>NEW.reserved
            OR (to_jsonb(NEW)-ARRAY['held','consumed','state','transition_version','claim_id',
              'resolution_sha256','updated_at','row_version']) IS DISTINCT FROM
              (to_jsonb(OLD)-ARRAY['held','consumed','state','transition_version','claim_id',
              'resolution_sha256','updated_at','row_version'])
            OR NOT ((OLD.state='HELD' AND NEW.state IN ('CLAIMED','RELEASED'))
              OR (OLD.state='CLAIMED' AND NEW.state IN ('CLAIMED','UNCERTAIN','RESOLVED'))
              OR (OLD.state='UNCERTAIN' AND NEW.state IN ('UNCERTAIN','RESOLVED')))
            OR (OLD.claim_id IS NOT NULL AND NEW.claim_id IS DISTINCT FROM OLD.claim_id)
            OR (NEW.state IN ('CLAIMED','UNCERTAIN') AND (NEW.claim_id IS NULL
              OR att.claim_id IS DISTINCT FROM NEW.claim_id
              OR att.state NOT IN ('CLAIMED','UNCERTAIN','OBSERVED')))
            OR (NEW.state IN ('CLAIMED','UNCERTAIN') AND NEW.held<>OLD.held)
            OR (NEW.state IN ('RESOLVED','RELEASED') AND NEW.held<>0)
            OR (NEW.state='RESOLVED' AND NEW.resolution_sha256 IS NULL)
          THEN RAISE EXCEPTION 'quota identity and uncertain exposure retained'; END IF;
        END IF;
        RETURN NEW;
      END IF;
      RAISE EXCEPTION 'unrecognized admission relation';
    END $$""",
)
TERMINAL_FUNCTIONS = (
    """
CREATE FUNCTION bam_finance.guard_terminal_evidence() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE item record; aid uuid; audit sbam.audit_log%ROWTYPE;
  created_at timestamptz; last_generation bigint;
  hold sbam.financial_reservations%ROWTYPE; budget sbam.financial_budgets%ROWTYPE;
BEGIN
  IF TG_OP IN ('DELETE','TRUNCATE') THEN
    RAISE EXCEPTION 'terminal evidence retained';
  END IF;
  IF TG_OP='UPDATE' AND TG_TABLE_NAME<>'financial_verifier_enrollments' THEN
    RAISE EXCEPTION 'terminal evidence immutable';
  END IF;
  FOR item IN SELECT key,value FROM jsonb_each_text(to_jsonb(NEW)) LOOP
    IF (right(item.key,7)='_sha256' OR right(item.key,12)='_fingerprint')
      AND item.value IS NOT NULL AND item.value !~ '^sha256:[0-9a-f]{64}$' THEN
      RAISE EXCEPTION 'invalid terminal evidence digest'; END IF;
    IF (right(item.key,3)='_at' OR item.key IN ('valid_from','valid_until'))
      AND item.value IS NOT NULL AND NOT isfinite(item.value::timestamptz) THEN
      RAISE EXCEPTION 'finite terminal clock required'; END IF;
    IF (item.key='id' OR right(item.key,3)='_id')
      AND item.value='00000000-0000-0000-0000-000000000000' THEN
      RAISE EXCEPTION 'zero terminal identity refused'; END IF;
    IF item.key IN ('key_version','verifier_kind') AND
      (item.value='' OR item.value<>btrim(item.value) OR item.value ~ '[[:cntrl:]]'
       OR octet_length(item.value)>CASE WHEN item.key='key_version' THEN 160 ELSE 128 END) THEN
      RAISE EXCEPTION 'exact bounded nonsecret verifier identifier required'; END IF;
    IF item.key IN ('actual_total','target_amount')
      AND item.value IN ('NaN','Infinity','-Infinity') THEN
      RAISE EXCEPTION 'finite exact terminal amount required'; END IF;
  END LOOP;
  IF TG_TABLE_NAME IN ('financial_verifier_enrollments','financial_terminal_resolutions',
                      'financial_resolution_conflicts') THEN aid=NEW.financial_account_id;
  ELSIF TG_TABLE_NAME='financial_resolution_outbox' THEN
    IF NEW.conflict_id IS NOT NULL THEN
      SELECT financial_account_id INTO aid FROM sbam.financial_resolution_conflicts
        WHERE id=NEW.conflict_id;
    ELSE
      SELECT financial_account_id INTO aid FROM sbam.financial_terminal_resolutions
        WHERE id=NEW.resolution_id;
    END IF;
  ELSE
    SELECT financial_account_id INTO aid FROM sbam.financial_terminal_resolutions
      WHERE id=NEW.resolution_id;
  END IF;
  PERFORM 1 FROM sbam.financial_accounts WHERE id=aid FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'original financial account missing'; END IF;
  IF TG_TABLE_NAME='financial_verifier_enrollments' THEN
    IF TG_OP='INSERT' THEN
      SELECT coalesce(max(generation),0) INTO last_generation
        FROM sbam.financial_verifier_enrollments WHERE authority_id=NEW.authority_id;
      IF NEW.generation<>last_generation+1 OR EXISTS(
        SELECT 1 FROM sbam.financial_verifier_enrollments WHERE authority_id=NEW.authority_id
          AND financial_account_id<>NEW.financial_account_id) THEN
        RAISE EXCEPTION 'monotonic account-bound verifier generation required'; END IF;
      IF NEW.retired_at IS NOT NULL OR NEW.retirement_audit_id IS NOT NULL THEN
        RAISE EXCEPTION 'enrollment cannot begin retired'; END IF;
      SELECT * INTO audit FROM sbam.audit_log WHERE id=NEW.audit_id;
      IF NOT FOUND OR audit.tenant_id IS NOT NULL OR audit.action<>'FINANCE_VERIFIER_ENROLLED'
        OR audit.entity_type<>'financial_verifier_enrollments'
        OR audit.entity_id IS DISTINCT FROM NEW.authority_id::text||':'||NEW.generation::text THEN
        RAISE EXCEPTION 'exact operator enrollment audit required'; END IF;
    ELSE
      SELECT at INTO created_at FROM sbam.audit_log WHERE id=OLD.audit_id;
      IF created_at IS NULL OR OLD.retired_at IS NOT NULL OR NEW.retired_at IS NULL
        OR NEW.retired_at<created_at OR NEW.retired_at>clock_timestamp()
        OR (to_jsonb(NEW)-ARRAY['retired_at','retirement_audit_id']) IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['retired_at','retirement_audit_id']) THEN
        RAISE EXCEPTION 'enrollment identity immutable; retirement terminal'; END IF;
      SELECT * INTO audit FROM sbam.audit_log WHERE id=NEW.retirement_audit_id;
      IF NOT FOUND OR audit.tenant_id IS NOT NULL OR audit.action<>'FINANCE_VERIFIER_RETIRED'
        OR audit.entity_type<>'financial_verifier_enrollments'
        OR audit.entity_id IS DISTINCT FROM NEW.authority_id::text||':'||NEW.generation::text THEN
        RAISE EXCEPTION 'exact operator retirement audit required'; END IF;
    END IF;
  ELSIF TG_TABLE_NAME='financial_resolution_conflicts' THEN
    SELECT * INTO hold FROM sbam.financial_reservations WHERE id=NEW.reservation_id;
    SELECT * INTO budget FROM sbam.financial_budgets WHERE id=hold.budget_id;
    IF budget.financial_account_id IS DISTINCT FROM aid OR NEW.reason NOT IN
      ('OPERATION_CHANGED','RESERVATION_ALREADY_RESOLVED','STALE_CAPTURE','VERIFIER_MISMATCH')
      THEN
      RAISE EXCEPTION 'exact scoped resolution quarantine required'; END IF;
  END IF;
  RETURN NEW;
END $$""",
    """
CREATE FUNCTION bam_finance.validate_resolution_v1(p_id uuid,p_applied boolean)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE receipt sbam.financial_terminal_resolutions%ROWTYPE;
  hold sbam.financial_reservations%ROWTYPE; budget sbam.financial_budgets%ROWTYPE;
  enrollment sbam.financial_verifier_enrollments%ROWTYPE;
  dispatch sbam.dispatch_price_bindings%ROWTYPE; inv sbam.admission_invocations%ROWTYPE;
  previous sbam.financial_budget_events%ROWTYPE;
  now_at timestamptz; first_at timestamptz; n bigint; m bigint; payload text; digest text;
BEGIN
  first_at=clock_timestamp();
  IF p_applied IS NULL THEN RAISE EXCEPTION 'explicit resolution phase required'; END IF;
  IF current_setting('transaction_isolation')<>'read committed' THEN
    RAISE EXCEPTION 'terminal command requires reviewed read committed protocol'; END IF;
  SELECT * INTO receipt FROM sbam.financial_terminal_resolutions WHERE id=p_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'retained terminal receipt missing'; END IF;
  PERFORM 1 FROM sbam.financial_accounts WHERE id=receipt.financial_account_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'financial account missing'; END IF;
  SELECT * INTO budget FROM sbam.financial_budgets WHERE id=receipt.budget_id FOR UPDATE;
  IF NOT FOUND OR budget.financial_account_id<>receipt.financial_account_id THEN
    RAISE EXCEPTION 'terminal budget binding mismatch'; END IF;
  SELECT * INTO enrollment FROM sbam.financial_verifier_enrollments
    WHERE authority_id=receipt.authority_id AND generation=receipt.enrollment_generation FOR
      SHARE;
  now_at=clock_timestamp();
  IF NOT FOUND OR enrollment.financial_account_id<>receipt.financial_account_id
    OR NOT enrollment.can_terminal OR enrollment.retired_at IS NOT NULL
    OR enrollment.key_version<>receipt.key_version
    OR NOT(enrollment.valid_from<=receipt.verified_at AND receipt.verified_at<=now_at
      AND now_at<least(enrollment.valid_until,receipt.valid_until))
    OR receipt.valid_until>receipt.verified_at+interval '60 seconds' THEN
    RAISE EXCEPTION 'current enrolled terminal authority and postwait freshness required'; END IF;
  SELECT * INTO hold FROM sbam.financial_reservations WHERE id=receipt.reservation_id FOR UPDATE;
  IF NOT FOUND OR hold.budget_id<>budget.id OR hold.dispatch_id<>receipt.dispatch_id
    OR hold.claim_id IS DISTINCT FROM receipt.claim_id
    OR (NOT p_applied AND (hold.state<>receipt.expected_reservation_state
      OR hold.revision<>receipt.expected_reservation_revision
      OR budget.revision<>receipt.expected_budget_revision))
    OR (p_applied AND (hold.state<>'RESOLVED'
      OR hold.revision<>receipt.expected_reservation_revision+1)) THEN
    RAISE EXCEPTION 'terminal claim/revision differs from serialized capture'; END IF;
  SELECT * INTO previous FROM sbam.financial_budget_events
    WHERE reservation_id=hold.id AND reservation_revision=receipt.expected_reservation_revision;
  IF NOT FOUND OR previous.next_state<>receipt.expected_reservation_state THEN
    RAISE EXCEPTION 'claimed financial predecessor missing'; END IF;
  SELECT * INTO dispatch FROM sbam.dispatch_price_bindings WHERE attempt_id=receipt.dispatch_id;
  SELECT * INTO inv FROM sbam.admission_invocations WHERE id=receipt.invocation_id;
  IF inv.id IS NULL OR dispatch.attempt_id IS NULL
    OR inv.financial_account_id<>receipt.financial_account_id
    OR dispatch.financial_account_id<>receipt.financial_account_id
    OR inv.backend<>'FINANCIAL' OR inv.tenant_id IS DISTINCT FROM hold.tenant_id THEN
    RAISE EXCEPTION 'original financial invocation/dispatch lineage mismatch'; END IF;
  IF EXISTS(SELECT 1 FROM sbam.expense_postings p JOIN sbam.expense_events e ON e.id=p.event_id
    WHERE e.financial_account_id=budget.financial_account_id AND e.currency=budget.currency
      AND NOT EXISTS(SELECT 1 FROM sbam.financial_budget_events applied
        WHERE applied.budget_id=budget.id AND applied.posting_id=p.id)) THEN
    RAISE EXCEPTION 'complete retained ledger reconciliation required'; END IF;
  IF jsonb_typeof(dispatch.attribution)<>'array' OR jsonb_array_length(dispatch.attribution)<>5
    OR dispatch.attribution->>0 IS DISTINCT FROM inv.tenant_id::text
    OR dispatch.attribution->>1 IS DISTINCT FROM inv.project_id::text
    OR dispatch.attribution->>2 IS DISTINCT FROM inv.user_id::text
    OR dispatch.attribution->>3 IS DISTINCT FROM inv.execution_id::text
    OR dispatch.attribution->>4 IS DISTINCT FROM dispatch.attempt_id::text THEN
    RAISE EXCEPTION 'exact immutable invocation attribution required'; END IF;
  SELECT '['||to_json('bam.finance-dispatch/v1'::text)::text||','||
    to_json(inv.id::text)::text||','||to_json(dispatch.attempt_id::text)::text||','||
    to_json(a.request_sha256)::text||','||to_json(inv.mode_generation::text)::text||','||
    replace(dispatch.attribution::text,' ','')||','||
    to_json(dispatch.financial_account_id::text)::text||','||
    to_json(dispatch.price_version_id::text)::text||','||to_json(dispatch.price_fingerprint)::text||','||
    to_json(dispatch.model)::text||','||
    to_json(to_char(dispatch.pricing_at AT TIME ZONE 'UTC',
      'YYYY-MM-DD"T"HH24:MI:SS.US')||'+00:00')::text||']'
    INTO payload FROM sbam.admission_attempts a
    WHERE a.id=receipt.dispatch_id AND a.invocation_id=inv.id;
  IF NOT FOUND OR 'sha256:'||encode(sha256(convert_to(payload,'UTF8')),'hex')
    <>receipt.dispatch_fingerprint THEN RAISE EXCEPTION 'original dispatch hash mismatch'; END IF;
  SELECT jsonb_build_array('bam.financial-reservation/v1',hold.id::text,budget.id::text,
    budget.financial_account_id::text,hold.dispatch_id::text,budget.currency,
    (hold.amount*1000000000000)::numeric(38,0)::text,dispatch.price_fingerprint,
    budget.policy_sha256,dispatch.attribution)::text INTO payload;
  IF 'sha256:'||encode(sha256(convert_to(replace(payload,' ',''),'UTF8')),'hex')
    <>hold.admission_sha256 THEN RAISE EXCEPTION 'original admission hash mismatch'; END IF;
  SELECT count(*),coalesce(max(ordinal),0) INTO n,m FROM sbam.admission_attempts
    WHERE invocation_id=inv.id;
  IF n<>receipt.census_count OR m<>n OR n NOT BETWEEN 1 AND 100 THEN
    RAISE EXCEPTION 'complete bounded invocation census required'; END IF;
  IF (SELECT count(*) FROM sbam.financial_resolution_attempts WHERE resolution_id=p_id)<>n
    OR EXISTS(SELECT 1 FROM sbam.admission_attempts a
      LEFT JOIN sbam.financial_resolution_attempts c ON c.resolution_id=p_id AND c.attempt_id=a.id
      LEFT JOIN sbam.financial_reservations h ON h.id=c.reservation_id
      WHERE a.invocation_id=inv.id AND (c.attempt_id IS NULL OR c.ordinal<>a.ordinal
        OR c.attempt_revision<>a.transition_version OR c.request_sha256<>a.request_sha256
        OR c.claim_id IS DISTINCT FROM a.claim_id
        OR c.reservation_id IS DISTINCT FROM a.financial_reservation_id
        OR (c.reservation_id IS NOT NULL AND (h.dispatch_id IS DISTINCT FROM a.id
          OR h.budget_id IS DISTINCT FROM budget.id OR h.claim_id IS DISTINCT FROM c.claim_id
          OR h.revision<>c.reservation_revision+
            CASE WHEN p_applied AND h.id=receipt.reservation_id THEN 1 ELSE 0 END))
        OR (c.closure='VERIFIED_UNSENT' AND (a.state NOT IN ('REFUSED','CANCELLED')
          OR a.claim_id IS NOT NULL OR (h.id IS NOT NULL AND h.state<>'RELEASED')))
        OR (c.closure IN ('VERIFIED_FINAL','VERIFIED_ZERO') AND
          (a.state NOT IN ('CLAIMED','UNCERTAIN','OBSERVED') OR a.claim_id IS NULL)) ))
    OR EXISTS(SELECT 1 FROM sbam.financial_resolution_attempts c
      JOIN sbam.admission_attempts a ON a.id=c.attempt_id
      WHERE c.resolution_id=p_id AND a.invocation_id<>inv.id) THEN
    RAISE EXCEPTION 'missing/unknown/changed invocation attempt closure'; END IF;
  IF NOT EXISTS(SELECT 1 FROM sbam.financial_resolution_attempts c WHERE c.resolution_id=p_id
    AND c.attempt_id=receipt.dispatch_id AND c.reservation_id=hold.id
    AND c.reservation_revision=receipt.expected_reservation_revision
    AND c.claim_id=receipt.claim_id AND c.reconciliation_sha256=receipt.reconciliation_sha256
    AND c.closure=CASE WHEN receipt.status='VERIFIED_ZERO' THEN 'VERIFIED_ZERO'
                      ELSE 'VERIFIED_FINAL' END)
      THEN
    RAISE EXCEPTION 'target hold is not the original invocation closure'; END IF;
  SELECT jsonb_build_array('bam.invocation-reconciliation/v1',inv.id::text,receipt.census_count,
    jsonb_agg(jsonb_build_array(c.attempt_id::text,c.ordinal,c.attempt_revision,c.request_sha256,
      c.closure,c.reservation_id::text,c.reservation_revision,c.claim_id::text,
      c.reconciliation_sha256) ORDER BY c.ordinal))::text INTO payload
    FROM sbam.financial_resolution_attempts c WHERE c.resolution_id=p_id;
  -- This array contains ONLY fixed ASCII namespace/enums, UUIDs, hashes, integers and NULL;
  -- no free-text/user field. Whitespace removal is therefore an exact canonical encoding.
  digest='sha256:'||encode(sha256(convert_to(replace(payload,' ',''),'UTF8')),'hex');
  IF digest<>receipt.census_sha256 THEN RAISE EXCEPTION 'census fingerprint mismatch'; END IF;
  SELECT count(*) INTO n FROM sbam.expense_events e
    WHERE e.financial_account_id=budget.financial_account_id AND e.currency=budget.currency
      AND e.attribution=dispatch.attribution;
  IF n>100 OR (SELECT count(*) FROM sbam.financial_resolution_effects WHERE resolution_id=p_id)<>n
    OR EXISTS(SELECT 1 FROM sbam.expense_events e
      LEFT JOIN sbam.financial_resolution_effects c ON c.resolution_id=p_id
        AND c.economic_event_id=e.id
      LEFT JOIN sbam.expense_postings p ON p.id=c.posting_id
      WHERE e.financial_account_id=budget.financial_account_id AND e.currency=budget.currency
        AND e.attribution=dispatch.attribution AND (c.posting_id IS NULL OR p.event_id<>e.id
          OR c.sequence<>e.latest_sequence OR p.sequence<>c.sequence
          OR p.fingerprint<>c.statement_fingerprint OR p.target_amount<>c.target_amount
          OR e.net_amount<>c.target_amount))
    OR EXISTS(SELECT 1 FROM sbam.financial_resolution_effects c
      JOIN sbam.expense_events e ON e.id=c.economic_event_id
      WHERE c.resolution_id=p_id AND (e.financial_account_id<>budget.financial_account_id
        OR e.currency<>budget.currency OR e.attribution<>dispatch.attribution))
    OR coalesce((SELECT sum(target_amount) FROM sbam.financial_resolution_effects
      WHERE resolution_id=p_id),0)<>receipt.actual_total THEN
    RAISE EXCEPTION 'complete original economic effects and latest targets required'; END IF;
  SELECT jsonb_build_array('bam.terminal-financial-request/v1',receipt.dispatch_fingerprint,
    hold.admission_sha256,receipt.expected_reservation_state,
    receipt.expected_reservation_revision::text,receipt.claim_id::text,
    receipt.reconciliation_sha256,receipt.census_sha256,coalesce(jsonb_agg(
      jsonb_build_array(c.posting_id::text,c.statement_fingerprint,c.sequence-1)
      ORDER BY c.posting_id::text,c.statement_fingerprint,c.sequence), '[]'::jsonb))::text
    INTO payload FROM sbam.financial_resolution_effects c WHERE c.resolution_id=p_id;
  digest='sha256:'||encode(sha256(convert_to(replace(payload,' ',''),'UTF8')),'hex');
  IF digest<>receipt.request_fingerprint THEN
    RAISE EXCEPTION 'terminal verifier challenge fingerprint mismatch'; END IF;
  -- key_version is free text: use its JSON string directly without stripping its whitespace.
  payload='['||to_json(digest)::text||','||to_json(receipt.status)::text||','||
    to_json((receipt.actual_total*1000000000000)::numeric(38,0)::text)::text||','||
    to_json(receipt.evidence_sha256)::text||','||to_json(receipt.authority_id::text)::text||','||
to_json(receipt.enrollment_generation::text)::text||','||to_json(receipt.key_version)::text||']';
  IF 'sha256:'||encode(sha256(convert_to(payload,'UTF8')),'hex')<>receipt.terminal_fingerprint
      THEN
    RAISE EXCEPTION 'terminal resolution fingerprint mismatch'; END IF;
  IF p_applied AND (NOT EXISTS(SELECT 1 FROM sbam.financial_budget_events e
      WHERE e.resolution_id=p_id AND e.kind='RESOLVE' AND e.reservation_id=hold.id
        AND e.reservation_revision=hold.revision AND e.operation_id=receipt.operation_id
        AND e.fingerprint=receipt.terminal_fingerprint
        AND e.revision=receipt.expected_budget_revision+1)
    OR NOT EXISTS(SELECT 1 FROM sbam.financial_resolution_outbox o
      WHERE o.resolution_id=p_id AND o.kind='FINANCIAL_RESOLVED')
    OR NOT EXISTS(SELECT 1 FROM sbam.audit_log a WHERE a.id=p_id AND a.tenant_id IS NULL
      AND a.entity_type='financial_terminal_resolutions' AND a.entity_id=p_id::text
      AND a.action='FINANCIAL_RESOLVED')) THEN
    RAISE EXCEPTION 'terminal resolution/event/audit/outbox must commit together'; END IF;
  now_at=clock_timestamp();
  IF now_at<first_at OR now_at>=least(enrollment.valid_until,receipt.valid_until) THEN
    RAISE EXCEPTION 'terminal eligibility expired/regressed after checks'; END IF;
END $$""",
    """
CREATE FUNCTION bam_finance.check_terminal_commit() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE rid uuid; cid uuid;
BEGIN
  IF TG_TABLE_NAME='financial_resolution_conflicts' THEN cid=NEW.id;
  ELSIF TG_TABLE_NAME='financial_resolution_outbox' THEN
    rid=NEW.resolution_id; cid=NEW.conflict_id;
  ELSIF TG_TABLE_NAME='financial_terminal_resolutions' THEN rid=NEW.id;
  ELSE rid=NEW.resolution_id; END IF;
  IF rid IS NOT NULL THEN PERFORM bam_finance.validate_resolution_v1(rid,true); END IF;
  IF cid IS NOT NULL AND NOT EXISTS(SELECT 1 FROM sbam.financial_resolution_outbox
    WHERE conflict_id=cid AND kind='FINANCIAL_RESOLUTION_QUARANTINED') THEN
    RAISE EXCEPTION 'terminal quarantine requires atomic outbox'; END IF;
  RETURN NULL;
END $$""",
    """
CREATE FUNCTION bam_finance.apply_terminal_v1(p_id uuid) RETURNS uuid
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE receipt sbam.financial_terminal_resolutions%ROWTYPE;
  hold sbam.financial_reservations%ROWTYPE; budget sbam.financial_budgets%ROWTYPE;
  eid uuid; now_at timestamptz;
BEGIN
  -- INVOKER/zero runtime grants in the disabled prototype. Production owner/outer EXECUTE
  -- requires separate reviewed deployment; no generic tenant/worker may call this entry.
  SELECT id INTO eid FROM sbam.financial_budget_events WHERE resolution_id=p_id;
  IF FOUND THEN RETURN eid; END IF; -- exact immutable fact replay, never a send capability
  PERFORM bam_finance.validate_resolution_v1(p_id,false);
  SELECT * INTO receipt FROM sbam.financial_terminal_resolutions WHERE id=p_id;
  SELECT * INTO hold FROM sbam.financial_reservations WHERE id=receipt.reservation_id FOR UPDATE;
  SELECT * INTO budget FROM sbam.financial_budgets WHERE id=receipt.budget_id FOR UPDATE;
  now_at=clock_timestamp();
  IF now_at>=receipt.valid_until OR budget.held<hold.amount THEN
    RAISE EXCEPTION 'fresh complete covered terminal exposure required'; END IF;
  UPDATE sbam.financial_reservations SET state='RESOLVED',revision=revision+1,
    changed_at=now_at WHERE id=hold.id AND revision=receipt.expected_reservation_revision;
  IF NOT FOUND THEN RAISE EXCEPTION 'terminal hold compare-and-set refused'; END IF;
  UPDATE sbam.financial_budgets SET held=held-hold.amount,revision=revision+1
    WHERE id=budget.id AND revision=receipt.expected_budget_revision;
  IF NOT FOUND THEN RAISE EXCEPTION 'terminal budget compare-and-set refused'; END IF;
  eid=p_id;
  INSERT INTO sbam.financial_budget_events(id,budget_id,operation_id,fingerprint,kind,revision,
    reservation_id,reservation_revision,resolution_id,next_state,held_delta,expense_delta,
    held_after,expense_after,recorded_at) VALUES(eid,budget.id,receipt.operation_id,
    receipt.terminal_fingerprint,'RESOLVE',budget.revision+1,hold.id,hold.revision+1,p_id,
    'RESOLVED',-hold.amount,0,budget.held-hold.amount,budget.net_expense,now_at);
  INSERT INTO sbam.financial_resolution_outbox(id,resolution_id,kind,recorded_at)
    VALUES(p_id,p_id,'FINANCIAL_RESOLVED',now_at);
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,correlation_id,
    idempotency_key,at) VALUES(p_id,NULL,'SYSTEM','FINANCIAL_RESOLVED',
    'financial_terminal_resolutions',p_id::text,p_id::text,p_id::text,now_at);
  IF clock_timestamp()>=receipt.valid_until THEN
    RAISE EXCEPTION 'terminal proof expired after final writes; rollback required'; END IF;
  RETURN eid;
END $$""",
)
CLAIMS_OLD = """
(state IN ('HELD','RELEASED') AND claim_id IS NULL) OR (state IN ('CLAIMED','UNCERTAIN') AND
      claim_id IS NOT NULL)"""
CLAIMS_NEW = """
(state IN ('HELD','RELEASED') AND claim_id IS NULL) OR (state IN
      ('CLAIMED','UNCERTAIN','RESOLVED') AND claim_id IS NOT NULL)"""
EVENT_OLD = """
(kind='EXPENSE' AND posting_id IS NOT NULL AND reservation_id IS NULL AND reservation_revision
      IS NULL AND next_state IS NULL) OR (kind IN ('ADMIT','CLAIM','UNCERTAIN','CANCEL') AND
      posting_id IS NULL AND reservation_id IS NOT NULL AND reservation_revision IS NOT NULL AND
      next_state IS NOT NULL)"""
EVENT_NEW = """
(kind='EXPENSE' AND posting_id IS NOT NULL AND reservation_id IS NULL AND reservation_revision
      IS NULL AND next_state IS NULL AND resolution_id IS NULL) OR (kind IN
      ('ADMIT','CLAIM','UNCERTAIN','CANCEL') AND posting_id IS NULL AND reservation_id IS NOT
      NULL AND reservation_revision IS NOT NULL AND next_state IS NOT NULL AND resolution_id IS
      NULL) OR (kind='RESOLVE' AND resolution_id IS NOT NULL AND posting_id IS NULL AND
      reservation_id IS NOT NULL AND reservation_revision IS NOT NULL AND next_state='RESOLVED')"""


def upgrade() -> None:
    bind = op.get_bind()
    if bind.scalar(text("SELECT to_regnamespace('bam_finance') IS NOT NULL")):
        raise RuntimeError("financial namespace collision; no adoption")
    for name in RELATIONS:
        if bind.scalar(text("SELECT to_regclass(:n) IS NOT NULL"), {"n": "sbam." + name}):
            raise RuntimeError("terminal relation collision; no adoption")
    if bind.scalar(
        text("""SELECT EXISTS(SELECT 1 FROM pg_default_acl d
        CROSS JOIN LATERAL aclexplode(d.defaclacl) a
        WHERE d.defaclrole=current_user::regrole::oid
          AND d.defaclnamespace IN (0,'sbam'::regnamespace::oid)
          AND d.defaclobjtype IN ('r','f') AND a.grantee<>d.defaclrole
          AND NOT(d.defaclobjtype='r' AND NOT a.is_grantable
            AND a.grantee=coalesce(to_regrole('sbam_app')::oid,0)))""")
    ):
        raise RuntimeError("unreviewed terminal default privileges")
    op.execute("""LOCK TABLE sbam.financial_accounts,sbam.financial_budgets,
        sbam.financial_reservations,sbam.financial_budget_events,sbam.audit_log,
        sbam.admission_invocations,sbam.admission_attempts,sbam.expense_events,
        sbam.expense_postings IN SHARE ROW EXCLUSIVE MODE NOWAIT""")
    counts = (
        "SELECT count(*) FROM (SELECT 1 FROM sbam.financial_reservations LIMIT 100001) q",
        "SELECT count(*) FROM (SELECT 1 FROM sbam.financial_budget_events LIMIT 100001) q",
    )
    for query in counts:
        if bind.scalar(text(query)) > 100000:
            raise RuntimeError("terminal migration requires reviewed large-table execution path")
    for name, ddl in OLD_FUNCTIONS.items():
        source = re.sub(r"\s+", " ", ddl.split("$$", 2)[1]).strip()
        found = bind.scalar(
            text("""SELECT count(*) FROM pg_proc p
            WHERE p.oid=to_regprocedure(:n) AND p.proowner=current_user::regrole::oid
              AND NOT p.prosecdef
              AND trim(regexp_replace(p.prosrc,'[[:space:]]+',' ','g'))=:source"""),
            {"n": "sbam." + name + "()", "source": source},
        )
        if found != 1:
            raise RuntimeError("terminal parent guard drift/owner mismatch")
    op.execute("CREATE SCHEMA bam_finance AUTHORIZATION CURRENT_USER")
    op.execute("REVOKE ALL ON SCHEMA bam_finance FROM PUBLIC")
    for ddl in TABLES:
        op.execute(ddl)
    for name in RELATIONS:
        op.execute(f"REVOKE ALL ON sbam.{name} FROM PUBLIC")
        if bind.scalar(text("SELECT to_regrole('sbam_app') IS NOT NULL")):
            op.execute(f"REVOKE ALL ON sbam.{name} FROM sbam_app")
    op.add_column(
        "financial_budget_events", Column("resolution_id", Uuid(), nullable=True), schema="sbam"
    )
    op.create_foreign_key(
        "fk_financial_budget_events_resolution_id_financial_term_11da",
        "financial_budget_events",
        "financial_terminal_resolutions",
        ["resolution_id"],
        ["id"],
        source_schema="sbam",
        referent_schema="sbam",
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_financial_budget_events_resolution_id",
        "financial_budget_events",
        ["resolution_id"],
        schema="sbam",
    )
    op.drop_constraint(
        op.f("ck_financial_reservations_claim_state_valid"),
        "financial_reservations",
        schema="sbam",
        type_="check",
    )
    op.create_check_constraint(
        "claim_state_valid", "financial_reservations", CLAIMS_NEW, schema="sbam"
    )
    op.drop_constraint(
        op.f("ck_financial_budget_events_source_kind_valid"),
        "financial_budget_events",
        schema="sbam",
        type_="check",
    )
    op.create_check_constraint(
        "source_kind_valid", "financial_budget_events", EVENT_NEW, schema="sbam"
    )
    for ddl in NEW_FUNCTIONS + TERMINAL_FUNCTIONS:
        op.execute(ddl)
    for name in RELATIONS:
        op.execute(
            f"CREATE TRIGGER {name}_guard BEFORE INSERT OR UPDATE OR DELETE ON sbam.{name} "
            "FOR EACH ROW EXECUTE FUNCTION bam_finance.guard_terminal_evidence()"
        )
        op.execute(
            f"CREATE TRIGGER {name}_retain BEFORE TRUNCATE ON sbam.{name} "
            "FOR EACH STATEMENT EXECUTE FUNCTION bam_finance.guard_terminal_evidence()"
        )
        if name != "financial_verifier_enrollments":
            op.execute(
                f"CREATE CONSTRAINT TRIGGER {name}_commit AFTER INSERT OR UPDATE ON sbam.{name} "
                "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
                "EXECUTE FUNCTION bam_finance.check_terminal_commit()"
            )
    for signature in (
        "guard_terminal_evidence()",
        "validate_resolution_v1(uuid,boolean)",
        "check_terminal_commit()",
        "apply_terminal_v1(uuid)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION bam_finance.{signature} FROM PUBLIC")
    if bind.scalar(
        text("""SELECT EXISTS(SELECT 1 FROM pg_class c
        CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
        WHERE c.relnamespace='sbam'::regnamespace AND c.relname=ANY(:names)
          AND a.grantee<>c.relowner)"""),
        {"names": list(RELATIONS)},
    ):
        raise RuntimeError("terminal evidence must remain owner-only")


def downgrade() -> None:
    op.execute(
        "LOCK TABLE "
        + ",".join("sbam." + n for n in RELATIONS)
        + ",sbam.financial_reservations,sbam.financial_budget_events "
        "IN ACCESS EXCLUSIVE MODE NOWAIT"
    )
    if op.get_bind().scalar(
        text("""SELECT
        EXISTS(SELECT 1 FROM sbam.financial_verifier_enrollments) OR
        EXISTS(SELECT 1 FROM sbam.financial_terminal_resolutions) OR
        EXISTS(SELECT 1 FROM sbam.financial_resolution_attempts) OR
        EXISTS(SELECT 1 FROM sbam.financial_resolution_effects) OR
        EXISTS(SELECT 1 FROM sbam.financial_resolution_conflicts) OR
        EXISTS(SELECT 1 FROM sbam.financial_resolution_outbox)""")
    ):
        raise RuntimeError("retained terminal evidence; nonempty downgrade refused")
    if op.get_bind().scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM sbam.financial_reservations "
            "WHERE state='RESOLVED') OR EXISTS(SELECT 1 FROM sbam.financial_budget_events "
            "WHERE resolution_id IS NOT NULL OR kind='RESOLVE')"
        )
    ):
        raise RuntimeError("terminal projections retained; security rollback refused")
    for ddl in OLD_FUNCTIONS.values():
        op.execute(ddl)
    op.drop_constraint(
        op.f("ck_financial_reservations_claim_state_valid"),
        "financial_reservations",
        schema="sbam",
        type_="check",
    )
    op.create_check_constraint(
        "claim_state_valid", "financial_reservations", CLAIMS_OLD, schema="sbam"
    )
    op.drop_constraint(
        op.f("ck_financial_budget_events_source_kind_valid"),
        "financial_budget_events",
        schema="sbam",
        type_="check",
    )
    op.create_check_constraint(
        "source_kind_valid", "financial_budget_events", EVENT_OLD, schema="sbam"
    )
    op.drop_column("financial_budget_events", "resolution_id", schema="sbam")
    for name in reversed(RELATIONS):
        op.drop_table(name, schema="sbam")
    for signature in (
        "apply_terminal_v1(uuid)",
        "check_terminal_commit()",
        "validate_resolution_v1(uuid,boolean)",
        "guard_terminal_evidence()",
    ):
        op.execute(f"DROP FUNCTION bam_finance.{signature}")
    op.execute("DROP SCHEMA bam_finance")
