# ruff: noqa: E501
"""Finance authority SQL: `bam_finance.reserve_v1` / `bam_finance.transition_v1` (RED candidate).

DRAFT for independent review — not installed by anything yet. See
`docs/security/finance-0116-reserve-foundation-red-packet.md` for the review packet (scope, open
design questions, deviations from `exposure.py`/`financial_reservations/repository.py`, test plan).

Ports the ALREADY-REVIEWED-IN-SUBSTANCE pure business logic of
`financial_reservations/exposure.py::admit` (F4 overspend) and the locked orchestration of
`financial_reservations/repository.py::reserve`/`transition` into a `bam_finance_owner`-owned
SECURITY DEFINER pair, callable by a dedicated finance principal (never the browser COMMAND
session — F1). Mirrors `db/auth_admission_sql.py::admit_session_v1`'s shape: one opaque refusal
(ERRCODE 28000), every guarded fact re-read under its own lock, no RPC under the lock (F2), a single
atomic commit of the business row + the `financial_budget_events` receipt.

Deliberate scope cut for this slice (flagged in the review packet, not a silent omission):
`FinancialExposureRepository.reconcile()` (apply pending `expense_postings` before admission) is NOT
ported. `reserve_v1` instead REFUSES if any unreconciled posting exists for the account/currency —
strictly more conservative than reconcile-then-admit, never a weaker check. Porting reconcile() is
follow-up work once the ledger writer (`accounting/ledger/repository.py::submit`) itself has a
routine, since reconcile reads that writer's own output.

Fingerprint note (resolved 2026-12-15, was an open question in the review packet): the existing
Python path computes one RFC 8785 (`sbam_contracts.canonical.sha256_of`) fingerprint and uses it
BOTH as `financial_reservations.admission_sha256` and as the operation-replay key compared under
`financial_budget_events.fingerprint`. RFC 8785 canonicalisation has no PL/pgSQL implementation
here, so this routine keeps its OWN SQL-native fingerprint (same technique as `admit_session_v1`:
`sha256(convert_to(jsonb_build_array(...)::text,'UTF8'))`) for the `financial_budget_events`
operation-replay key — that part was never externally cross-checked and stays as-is.
`admission_sha256` is different: migration 0096's `validate_resolution_v1` (terminal settlement,
frozen DDL) recomputes and compares it against a specific 10-element array/namespace
(`'bam.financial-reservation/v1', reservation_id, budget_id, account_id, dispatch_id, currency,
amount*1e12, dispatch.price_fingerprint, budget.policy_sha256, dispatch.attribution`). A
`grep -rn "admission_sha256" server/ --include="*.py"` outside SQL-routine strings/tests showed
exactly two consumers of the column's value: the legacy Python path (which already writes this
exact shape) and 0096's own cross-check — nothing else reads or recomputes from it, so switching
`reserve_v1` to store 0096's expected value instead of its own ad hoc one is safe and carries no
other caller. `reserve_v1` now computes and stores that value directly (see `admission_fp` below);
it no longer stores its own 7-element shape in this column.

No R2-R5 (TARGET-LOCK-PROTOCOL) checks: finance records are global/platform-level, not per-tenant
RLS rows (`docs/database/terminal-finance-migration-plan.md` §"deny-first SECURITY_AUTHORITY
classification"). Tenant attribution comes only from the immutable `dispatch_price_bindings` row via
`p_dispatch_id`, never from a caller-supplied tenant argument — a dedicated finance principal, not a
browser session, invokes this (F1); R2-R5 do not apply to it the way they do a COMMAND writer.
"""

OWNER = "bam_finance_owner"

RESERVE_SIGNATURE = "bam_finance.reserve_v1(uuid,text,uuid,uuid,numeric,uuid,bigint)"
TRANSITION_SIGNATURE = "bam_finance.transition_v1(uuid,text,uuid,uuid,bigint,bigint,text,uuid)"
SIGNATURES = (RESERVE_SIGNATURE, TRANSITION_SIGNATURE)

RESERVE_SQL = r"""
CREATE FUNCTION bam_finance.reserve_v1(
 p_account_id uuid, p_currency text, p_reservation_id uuid, p_dispatch_id uuid,
 p_amount numeric, p_operation_id uuid, p_expected_revision bigint)
RETURNS TABLE(outcome text, reservation_id uuid, reservation_revision bigint, budget_revision bigint)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
 budget record; dispatch record; price record; prior record; fp text; admission_fp text;
 now_ts timestamptz; new_held numeric; existing_dispatch uuid;
BEGIN
 IF p_account_id IS NULL OR p_currency IS NULL OR p_currency !~ '^[A-Z]{3}$'
  OR p_reservation_id IS NULL OR p_reservation_id='00000000-0000-0000-0000-000000000000'::uuid
  OR p_dispatch_id IS NULL OR p_dispatch_id='00000000-0000-0000-0000-000000000000'::uuid
  OR p_amount IS NULL OR p_amount<0 OR scale(p_amount)>12
  OR p_operation_id IS NULL OR p_operation_id='00000000-0000-0000-0000-000000000000'::uuid
  OR p_expected_revision IS NULL OR p_expected_revision<1 THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 -- R6: account then budget, in that order, FOR NO KEY UPDATE (never the advisory lock).
 PERFORM 1 FROM sbam.financial_accounts WHERE id=p_account_id FOR NO KEY UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
 SELECT b.* INTO budget FROM sbam.financial_budgets b
  WHERE b.financial_account_id=p_account_id AND b.currency=p_currency FOR NO KEY UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
 now_ts:=clock_timestamp();
 -- Cast through a FIXED typmod before hashing: a bare ::text cast would let two textually
 -- different-scale literals for the SAME economic value (e.g. '100.00' vs '100.0' vs '100',
 -- all equal under NUMERIC's own equality) produce two different fingerprints for what must be
 -- one replay. numeric(28,12) always prints exactly 12 fractional digits, so the same value
 -- hashes the same way regardless of how the caller wrote or re-derived it.
 fp:=encode(sha256(convert_to(jsonb_build_array(
  'bam.finance-reserve/v1',p_reservation_id,p_dispatch_id,p_account_id,p_currency,
  p_amount::numeric(28,12)::text,budget.policy_sha256)::text,'UTF8')),'hex');
 fp:='sha256:'||fp;
 -- Replay/conflict on (budget_id, operation_id), same key as financial_budget_events.
 SELECT e.* INTO prior FROM sbam.financial_budget_events e
  WHERE e.budget_id=budget.id AND e.operation_id=p_operation_id;
 IF FOUND THEN
  IF prior.fingerprint IS DISTINCT FROM fp THEN
   RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
  END IF;
  RETURN QUERY SELECT 'replay'::text,prior.reservation_id,prior.reservation_revision,prior.revision;
  RETURN;
 END IF;
 -- A dispatch is reserved exactly once, ever, regardless of operation_id (dispatch_id is UNIQUE).
 SELECT r.dispatch_id INTO existing_dispatch FROM sbam.financial_reservations r
  WHERE r.dispatch_id=p_dispatch_id;
 IF FOUND THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
 IF budget.revision<>p_expected_revision THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 -- reconcile() is not ported in this slice: refuse rather than admit over an unreconciled backlog
 -- (strictly more conservative than reconcile-then-admit; see module docstring).
 PERFORM 1 FROM sbam.expense_postings ep JOIN sbam.expense_events ee ON ee.id=ep.event_id
  WHERE ee.financial_account_id=p_account_id AND ee.currency=p_currency
   AND NOT EXISTS (SELECT 1 FROM sbam.financial_budget_events be
                   WHERE be.budget_id=budget.id AND be.posting_id=ep.id)
  LIMIT 1;
 IF FOUND THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
 -- Original dispatch/price binding, re-validated from stored, already-committed evidence only
 -- (column equality against stored fingerprints; no hash recomputation here — see docstring).
 SELECT d.* INTO dispatch FROM sbam.dispatch_price_bindings d WHERE d.attempt_id=p_dispatch_id;
 IF NOT FOUND OR dispatch.financial_account_id<>p_account_id
  OR (dispatch.attribution->>0) IS DISTINCT FROM dispatch.tenant_id::text THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 SELECT pv.currency,pv.effective_from,pv.effective_until INTO price FROM sbam.usage_price_versions pv
  WHERE pv.id=dispatch.price_version_id AND pv.financial_account_id=dispatch.financial_account_id
   AND pv.model=dispatch.model AND pv.fingerprint=dispatch.price_fingerprint;
 IF NOT FOUND OR price.currency<>p_currency
  OR NOT (price.effective_from<=dispatch.pricing_at AND dispatch.pricing_at<price.effective_until) THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 -- F4: overspend impossible under concurrency (budget row held FOR NO KEY UPDATE since R6 above).
 new_held:=budget.held+p_amount;
 IF budget.net_expense+new_held>budget.cap THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 -- Stored in `financial_reservations.admission_sha256`: the EXACT array/namespace migration 0096's
 -- `validate_resolution_v1` recomputes and cross-checks at terminal settlement (reviewer-confirmed,
 -- 2026-12-15 — replaces this routine's own 7-element replay-key shape for this column only; the
 -- `financial_budget_events.fingerprint` replay key above is untouched, a separate concern that
 -- happens to share a hashing technique).
 admission_fp:=encode(sha256(convert_to(replace(jsonb_build_array(
  'bam.financial-reservation/v1',p_reservation_id,budget.id,p_account_id,p_dispatch_id,p_currency,
  (p_amount*1000000000000)::numeric(38,0)::text,dispatch.price_fingerprint,budget.policy_sha256,
  dispatch.attribution)::text,' ',''),'UTF8')),'hex');
 admission_fp:='sha256:'||admission_fp;
 INSERT INTO sbam.financial_reservations(id,budget_id,dispatch_id,tenant_id,amount,
  admission_sha256,state,revision,claim_id,admitted_at,changed_at)
 VALUES(p_reservation_id,budget.id,p_dispatch_id,dispatch.tenant_id,p_amount,admission_fp,'HELD',1,
  NULL,now_ts,now_ts);
 UPDATE sbam.financial_budgets SET held=new_held,revision=revision+1 WHERE id=budget.id;
 INSERT INTO sbam.financial_budget_events(id,budget_id,operation_id,fingerprint,kind,revision,
  reservation_id,reservation_revision,posting_id,next_state,held_delta,expense_delta,held_after,
  expense_after,recorded_at)
 VALUES(gen_random_uuid(),budget.id,p_operation_id,fp,'ADMIT',budget.revision+1,p_reservation_id,1,
  NULL,'HELD',p_amount,0,new_held,budget.net_expense,now_ts);
 RETURN QUERY SELECT 'applied'::text,p_reservation_id,1::bigint,budget.revision+1;
EXCEPTION WHEN unique_violation OR check_violation OR foreign_key_violation
 OR numeric_value_out_of_range OR no_data_found OR too_many_rows THEN
 RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
END $$;
ALTER FUNCTION bam_finance.reserve_v1(uuid,text,uuid,uuid,numeric,uuid,bigint) OWNER TO bam_finance_owner;
REVOKE ALL ON FUNCTION bam_finance.reserve_v1(uuid,text,uuid,uuid,numeric,uuid,bigint) FROM PUBLIC;
"""

TRANSITION_SQL = r"""
CREATE FUNCTION bam_finance.transition_v1(
 p_account_id uuid, p_currency text, p_reservation_id uuid, p_operation_id uuid,
 p_expected_reservation_revision bigint, p_expected_budget_revision bigint, p_kind text,
 p_claim_id uuid)
RETURNS TABLE(outcome text, reservation_id uuid, reservation_revision bigint, budget_revision bigint)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
 budget record; reservation record; prior record; fp text; now_ts timestamptz; new_held numeric;
BEGIN
 IF p_account_id IS NULL OR p_currency IS NULL OR p_currency !~ '^[A-Z]{3}$'
  OR p_reservation_id IS NULL OR p_reservation_id='00000000-0000-0000-0000-000000000000'::uuid
  OR p_operation_id IS NULL OR p_operation_id='00000000-0000-0000-0000-000000000000'::uuid
  OR p_expected_reservation_revision IS NULL OR p_expected_reservation_revision<1
  OR p_expected_budget_revision IS NULL OR p_expected_budget_revision<1
  OR p_kind IS NULL OR p_kind NOT IN ('CLAIM','UNCERTAIN','CANCEL')
  OR (p_kind='CLAIM' AND (p_claim_id IS NULL OR p_claim_id='00000000-0000-0000-0000-000000000000'::uuid))
  OR (p_kind='CANCEL' AND p_claim_id IS NOT NULL) THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 PERFORM 1 FROM sbam.financial_accounts WHERE id=p_account_id FOR NO KEY UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
 SELECT b.* INTO budget FROM sbam.financial_budgets b
  WHERE b.financial_account_id=p_account_id AND b.currency=p_currency FOR NO KEY UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
 SELECT r.* INTO reservation FROM sbam.financial_reservations r
  WHERE r.id=p_reservation_id AND r.budget_id=budget.id FOR NO KEY UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
 now_ts:=clock_timestamp();
 fp:=encode(sha256(convert_to(jsonb_build_array(
  'bam.finance-transition/v1',p_reservation_id,p_kind,p_expected_reservation_revision,
  p_claim_id)::text,'UTF8')),'hex');
 fp:='sha256:'||fp;
 SELECT e.* INTO prior FROM sbam.financial_budget_events e
  WHERE e.budget_id=budget.id AND e.operation_id=p_operation_id;
 IF FOUND THEN
  IF prior.fingerprint IS DISTINCT FROM fp THEN
   RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
  END IF;
  RETURN QUERY SELECT 'replay'::text,prior.reservation_id,prior.reservation_revision,prior.revision;
  RETURN;
 END IF;
 IF budget.revision<>p_expected_budget_revision
  OR reservation.revision<>p_expected_reservation_revision THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 IF now_ts<reservation.changed_at THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 new_held:=budget.held;
 IF p_kind='CLAIM' AND reservation.state='HELD' THEN
  UPDATE sbam.financial_reservations SET state='CLAIMED',claim_id=p_claim_id,
   revision=revision+1,changed_at=now_ts WHERE id=p_reservation_id;
 ELSIF p_kind='UNCERTAIN' AND reservation.state='CLAIMED'
  AND reservation.claim_id IS NOT DISTINCT FROM p_claim_id THEN
  UPDATE sbam.financial_reservations SET state='UNCERTAIN',
   revision=revision+1,changed_at=now_ts WHERE id=p_reservation_id;
 ELSIF p_kind='CANCEL' AND reservation.state='HELD' THEN
  new_held:=budget.held-reservation.amount;
  IF new_held<0 THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
  UPDATE sbam.financial_reservations SET state='RELEASED',
   revision=revision+1,changed_at=now_ts WHERE id=p_reservation_id;
 ELSE
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 UPDATE sbam.financial_budgets SET held=new_held,revision=revision+1 WHERE id=budget.id;
 INSERT INTO sbam.financial_budget_events(id,budget_id,operation_id,fingerprint,kind,revision,
  reservation_id,reservation_revision,posting_id,next_state,held_delta,expense_delta,held_after,
  expense_after,recorded_at)
 VALUES(gen_random_uuid(),budget.id,p_operation_id,fp,p_kind,budget.revision+1,p_reservation_id,
  reservation.revision+1,NULL,
  CASE p_kind WHEN 'CLAIM' THEN 'CLAIMED' WHEN 'UNCERTAIN' THEN 'UNCERTAIN' ELSE 'RELEASED' END,
  new_held-budget.held,0,new_held,budget.net_expense,now_ts);
 RETURN QUERY SELECT 'applied'::text,p_reservation_id,reservation.revision+1,budget.revision+1;
EXCEPTION WHEN unique_violation OR check_violation OR foreign_key_violation
 OR numeric_value_out_of_range OR no_data_found OR too_many_rows THEN
 RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
END $$;
ALTER FUNCTION bam_finance.transition_v1(uuid,text,uuid,uuid,bigint,bigint,text,uuid)
 OWNER TO bam_finance_owner;
REVOKE ALL ON FUNCTION bam_finance.transition_v1(uuid,text,uuid,uuid,bigint,bigint,text,uuid)
 FROM PUBLIC;
"""

ROUTINES_SQL = RESERVE_SQL + "\n" + TRANSITION_SQL


def reserve_ddl() -> tuple[str, ...]:
    """Maintenance install (run by `tenancy.provisioning.install_finance_authority`, by the schema
    owner, on top of the EXISTING `bam_finance` schema from migration 0096). Creates nothing a
    request can reach: zero EXECUTE grantees are installed here (no production caller — that is a
    separate, held gate per the posted finance-authority-contract.md HOLD POLICY).
    """
    return (
        "GRANT USAGE ON SCHEMA bam_finance TO " + OWNER,
        "GRANT USAGE ON SCHEMA sbam TO " + OWNER,
        # SELECT ... FOR NO KEY UPDATE (lock-only; no column of this table is ever written by
        # either routine) still requires table-level UPDATE per PostgreSQL's row-locking ACL check.
        f"GRANT SELECT, UPDATE ON sbam.financial_accounts TO {OWNER}",
        f"GRANT SELECT,UPDATE(held,revision) ON sbam.financial_budgets TO {OWNER}",
        f"GRANT SELECT,INSERT ON sbam.financial_reservations TO {OWNER}",
        f"GRANT UPDATE(state,claim_id,revision,changed_at) ON sbam.financial_reservations TO {OWNER}",
        f"GRANT SELECT,INSERT ON sbam.financial_budget_events TO {OWNER}",
        f"GRANT SELECT ON sbam.dispatch_price_bindings TO {OWNER}",
        f"GRANT SELECT ON sbam.usage_price_versions TO {OWNER}",
        f"GRANT SELECT ON sbam.expense_postings TO {OWNER}",
        f"GRANT SELECT ON sbam.expense_events TO {OWNER}",
        ROUTINES_SQL,
    )
