# ruff: noqa: E501
"""Finance authority SQL: `bam_finance.settle_v1` (RED candidate, terminal settlement).

DRAFT for independent review. Unblocks `finance_gateway.py::FinanceGateway.publish`
(`PublishCall`), whose `account_id/currency/reservation_id/operation_id/claim_id/result_sha256`
shape is this routine's own argument list — no change needed on the caller side.

Why this exists (see `docs/security/finance-authority-contract.md` §7/§9 amendment and the
2026-12-15 terminal-settlement entry in `docs/security/completion-decision-register.md`):
migration 0096 (already applied, frozen) built a COMPLETE terminal-settlement implementation
(`bam_finance.apply_terminal_v1`, `validate_resolution_v1`, `guard_terminal_evidence`,
`check_terminal_commit`) with zero EXECUTE grantees and no `SECURITY DEFINER` — the logic is
live and its triggers are unconditionally enforced on all 6 terminal tables, but nothing can
call it. This routine is that missing caller: it constructs a conforming
`financial_terminal_resolutions` (+ `financial_resolution_attempts` + `financial_resolution_effects`)
receipt from `reserve_v1`'s own already-committed state and calls `apply_terminal_v1` in the same
transaction. It does NOT touch, edit or reimplement 0096 — every fingerprint formula below is
copied verbatim from `0096_terminal_finance_resolution.py::TERMINAL_FUNCTIONS` (the live source of
truth) so that `validate_resolution_v1`'s own independent recomputation, run automatically by the
DEFERRED constraint trigger at commit, agrees byte-for-byte. A mismatch anywhere fails the whole
transaction (fails closed), never silently inserts bad evidence.

Scope cut for this slice (named, not a silent omission — see the contract's loud gate, §9):
`status='VERIFIED_ZERO'` / `actual_total=0` ONLY. If any real `expense_events` already exist for
the dispatch's account/currency/attribution (e.g. from the still-unmigrated legacy ledger path),
this routine REFUSES rather than attempt a priced `FINALIZED` settlement — pricing isn't routed
yet (`metering::ingest`/`accounting::submit` have no routine), so there is nothing independently
verified to assert a real dollar amount from. This is a NAMED, BLOCKING precondition: the
degenerate, self-populated verifier path this routine uses is acceptable ONLY because it never
asserts a real net_expense. It MUST be revisited and very likely replaced with real independent
verification before this routine, or any successor, ever books one.

The intended shape of that successor already exists, unwired: `sbam_api.llm_admission.finance_ports`
(`FinanceVerifier` protocol, `Attestation`, `TerminalCertificate`, `plan_resolution`) — a Python-side
contract for an externally-authenticated verifier result ("Constructing these internal values/hashes
is not authentication", per its own docstring), currently exercised only by
`test_terminal_finance_settlement_postgres.py`'s own fixtures, not by any production caller. A real
`FinanceVerifier.terminal()` implementation would produce the `TerminalCertificate` this routine
currently fabricates internally; `plan_resolution` would replace this routine's own fingerprint/
census arithmetic with its already-reviewed Python equivalent, which a thin SQL writer would then
persist. Reviewer-confirmed 2026-12-15: no conflict with this routine as it stands today.

Verifier enrollment (`financial_verifier_enrollments`) is READ-ONLY here, by design (reviewer
direction, 2026-12-15): this routine never creates or retires an enrollment — an automated path
that provisions its own verifier identity and then satisfies it is circular, even though the live
trigger keeps the DATA honest. Enrollment is a one-time, operator-driven CLI step
(`python -m sbam_api.financial_reservations.terminal_admin enroll`), same shape as
`super_admin.admin`. This routine refuses opaquely if no current, `can_terminal` enrollment
exists for the account.

Known, inherited (not introduced) race: `validate_resolution_v1`'s own invocation-wide census
check re-reads `admission_attempts` fresh at commit time (a new READ COMMITTED snapshot). If a
sibling admission attempt under the same invocation commits between this routine's own census
snapshot and the deferred trigger firing, the commit-time count will disagree with the captured
`census_count` and the whole transaction aborts (`'complete bounded invocation census required'`)
— a safe refusal, not silent corruption. This race is a property of 0096's own frozen design
(which this routine cannot alter), not something this slice introduces.
"""

OWNER = "bam_finance_owner"

SETTLE_SIGNATURE = "bam_finance.settle_v1(uuid,text,uuid,uuid,uuid,text)"
SIGNATURES = (SETTLE_SIGNATURE,)

SETTLE_SQL = r"""
CREATE FUNCTION bam_finance.settle_v1(
 p_account_id uuid, p_currency text, p_reservation_id uuid, p_operation_id uuid,
 p_claim_id uuid, p_result_sha256 text)
RETURNS TABLE(outcome text, reservation_id uuid, reservation_revision bigint, budget_revision bigint)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
 budget record; hold record; dispatch record; att0 record; inv record; enrollment record;
 prior record; now_ts timestamptz; valid_until_ts timestamptz; resolution_id uuid;
 evidence_fp text; reconciliation_fp text; dispatch_fp text;
 census_count bigint; census_payload text; census_fp text;
 request_payload text; request_fp text; terminal_payload text; terminal_fp text;
BEGIN
 IF p_account_id IS NULL OR p_currency IS NULL OR p_currency !~ '^[A-Z]{3}$'
  OR p_reservation_id IS NULL OR p_reservation_id='00000000-0000-0000-0000-000000000000'::uuid
  OR p_operation_id IS NULL OR p_operation_id='00000000-0000-0000-0000-000000000000'::uuid
  OR p_claim_id IS NULL OR p_claim_id='00000000-0000-0000-0000-000000000000'::uuid
  OR p_result_sha256 IS NULL OR p_result_sha256 !~ '^sha256:[0-9a-f]{64}$' THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 -- R6: account then budget, same lock order as reserve_v1/transition_v1.
 PERFORM 1 FROM sbam.financial_accounts WHERE id=p_account_id FOR NO KEY UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
 SELECT b.* INTO budget FROM sbam.financial_budgets b
  WHERE b.financial_account_id=p_account_id AND b.currency=p_currency FOR NO KEY UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
 -- Replay/conflict on (budget_id, operation_id), same key shape as reserve_v1/transition_v1 —
 -- but, unlike their own `fp`, this can't be `terminal_fingerprint` itself: that value is derived
 -- from `resolution_id`, a fresh random UUID every call, so a genuine replay would never recompute
 -- the same one. `evidence_fp` is deliberately built ONLY from the caller's own stable args
 -- (reservation/operation/claim/result — no resolution_id), so it reproduces identically on a
 -- real replay and differs on a real key-reuse conflict.
 evidence_fp:='sha256:'||encode(sha256(convert_to(jsonb_build_array(
  'bam.finance-settle-evidence/v1',p_reservation_id,p_operation_id,p_claim_id,
  p_result_sha256)::text,'UTF8')),'hex');
 SELECT e.* INTO prior FROM sbam.financial_budget_events e
  WHERE e.budget_id=budget.id AND e.operation_id=p_operation_id;
 IF FOUND THEN
  IF prior.kind<>'RESOLVE' OR prior.reservation_id<>p_reservation_id THEN
   RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
  END IF;
  PERFORM 1 FROM sbam.financial_terminal_resolutions t
   WHERE t.id=prior.resolution_id AND t.evidence_sha256=evidence_fp;
  IF NOT FOUND THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
  RETURN QUERY SELECT 'replay'::text,prior.reservation_id,prior.reservation_revision,prior.revision;
  RETURN;
 END IF;
 SELECT r.* INTO hold FROM sbam.financial_reservations r
  WHERE r.id=p_reservation_id FOR NO KEY UPDATE;
 IF NOT FOUND OR hold.budget_id<>budget.id OR hold.state NOT IN ('CLAIMED','UNCERTAIN')
  OR hold.claim_id IS DISTINCT FROM p_claim_id THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 SELECT d.* INTO dispatch FROM sbam.dispatch_price_bindings d WHERE d.attempt_id=hold.dispatch_id;
 IF NOT FOUND OR dispatch.financial_account_id<>p_account_id THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 SELECT a.* INTO att0 FROM sbam.admission_attempts a WHERE a.id=hold.dispatch_id;
 IF NOT FOUND THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
 SELECT i.* INTO inv FROM sbam.admission_invocations i WHERE i.id=att0.invocation_id;
 IF NOT FOUND OR inv.financial_account_id<>p_account_id OR inv.backend<>'FINANCIAL'
  OR inv.tenant_id IS DISTINCT FROM hold.tenant_id THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 -- Verifier enrollment: READ-ONLY. Never created/retired here (operator CLI only, by design).
 SELECT * INTO enrollment FROM sbam.financial_verifier_enrollments
  WHERE financial_account_id=p_account_id AND retired_at IS NULL AND can_terminal
  ORDER BY generation DESC LIMIT 1 FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
 now_ts:=clock_timestamp();
 IF NOT (enrollment.valid_from<=now_ts AND now_ts<enrollment.valid_until) THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 -- Scope cut (see module docstring): VERIFIED_ZERO/actual_total=0 only, this slice.
 PERFORM 1 FROM sbam.expense_events e
  WHERE e.financial_account_id=budget.financial_account_id AND e.currency=budget.currency
   AND e.attribution=dispatch.attribution LIMIT 1;
 IF FOUND THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
 -- `validate_resolution_v1` (0096) requires `verified_at < valid_until <= verified_at + 60s`
 -- (matches `finance_ports.Attestation.__post_init__`'s own identical bound) and stay inside the
 -- enrollment's own window; refuse if that collapses to an empty/past window.
 valid_until_ts:=least(enrollment.valid_until,now_ts+interval '60 seconds');
 IF valid_until_ts<=now_ts THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 resolution_id:=gen_random_uuid();
 reconciliation_fp:='sha256:'||encode(sha256(convert_to(jsonb_build_array(
  'bam.finance-settle-reconciliation/v1',resolution_id,p_reservation_id,hold.revision,
  p_claim_id,p_operation_id)::text,'UTF8')),'hex');
 -- dispatch_fingerprint: copied verbatim from 0096's own `validate_resolution_v1` recomputation
 -- (manual concat, NOT jsonb_build_array+replace — matches the live validator byte-for-byte).
 dispatch_fp:='sha256:'||encode(sha256(convert_to(
  '['||to_json('bam.finance-dispatch/v1'::text)::text||','||
  to_json(inv.id::text)::text||','||to_json(dispatch.attempt_id::text)::text||','||
  to_json(att0.request_sha256)::text||','||to_json(inv.mode_generation::text)::text||','||
  replace(dispatch.attribution::text,' ','')||','||
  to_json(dispatch.financial_account_id::text)::text||','||
  to_json(dispatch.price_version_id::text)::text||','||to_json(dispatch.price_fingerprint)::text||','||
  to_json(dispatch.model)::text||','||
  to_json(to_char(dispatch.pricing_at AT TIME ZONE 'UTC',
   'YYYY-MM-DD"T"HH24:MI:SS.US')||'+00:00')::text||']','UTF8')),'hex');
 -- Census: every admission_attempts row under this invocation gets a resolution_attempts row.
 -- Closure per 0096's own census check: VERIFIED_UNSENT for a REFUSED/CANCELLED attempt with no
 -- claim (and its reservation, if any, RELEASED); VERIFIED_ZERO (this slice is always zero-dollar)
 -- for a CLAIMED/UNCERTAIN/OBSERVED attempt. The one being settled gets its own `reconciliation_fp`;
 -- siblings get their own independent, internally-consistent fingerprint. Neither closure is valid
 -- for a still-open (PREPARED/ADMITTED) sibling, so the whole invocation must already be closed
 -- out before any one of its reservations can be settled — refuse opaquely rather than let the
 -- deferred trigger discover it with its own, non-opaque message.
 SELECT count(*) INTO census_count FROM sbam.admission_attempts a WHERE a.invocation_id=inv.id;
 IF census_count NOT BETWEEN 1 AND 100 THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 PERFORM 1 FROM sbam.admission_attempts a WHERE a.invocation_id=inv.id
  AND a.state NOT IN ('REFUSED','CANCELLED','CLAIMED','UNCERTAIN','OBSERVED') LIMIT 1;
 IF FOUND THEN RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000'; END IF;
 -- `guard_terminal_evidence` refuses ANY update to this table (it's write-once evidence), so every
 -- field — including the two fingerprints that depend on the census below — must be computed
 -- BEFORE the single INSERT, never patched in after. census_sha256 therefore comes from a CTE
 -- over `admission_attempts`/`financial_reservations` directly (not a read-back of
 -- `financial_resolution_attempts`, since nothing is inserted into it yet — the FK runs the other
 -- way: those child rows can only be inserted once this parent row exists).
 -- Inner aliases are deliberately NOT named `reservation_id`/`reservation_revision`: those are
 -- this function's own OUT-parameter names (RETURNS TABLE), visible as PL/pgSQL variables
 -- throughout the body, and a bare column reference of the same name is ambiguous.
 SELECT jsonb_build_array('bam.invocation-reconciliation/v1',inv.id::text,census_count,
   jsonb_agg(jsonb_build_array(attempt_id::text,ordinal,attempt_revision,request_sha256,closure,
     att_reservation_id::text,att_reservation_revision,claim_id::text,reconciliation_sha256)
     ORDER BY ordinal))::text INTO census_payload
  FROM (
   SELECT a.id AS attempt_id,a.ordinal,a.transition_version AS attempt_revision,a.request_sha256,
    a.financial_reservation_id AS att_reservation_id,h2.revision AS att_reservation_revision,
    a.claim_id,
    CASE WHEN a.state IN ('REFUSED','CANCELLED') AND a.claim_id IS NULL
     AND (h2.id IS NULL OR h2.state='RELEASED') THEN 'VERIFIED_UNSENT'
    ELSE 'VERIFIED_ZERO' END AS closure,
    CASE WHEN a.id=att0.id THEN reconciliation_fp
    ELSE 'sha256:'||encode(sha256(convert_to(jsonb_build_array(
     'bam.finance-settle-sibling-reconciliation/v1',resolution_id,a.id)::text,'UTF8')),'hex')
    END AS reconciliation_sha256
   FROM sbam.admission_attempts a
   LEFT JOIN sbam.financial_reservations h2 ON h2.id=a.financial_reservation_id
   WHERE a.invocation_id=inv.id
  ) computed;
 census_fp:='sha256:'||encode(sha256(convert_to(replace(census_payload,' ',''),'UTF8')),'hex');
 -- request_fingerprint: zero `financial_resolution_effects` rows this slice (VERIFIED_ZERO), so
 -- the effects array is always the literal empty array.
 SELECT jsonb_build_array('bam.terminal-financial-request/v1',dispatch_fp,hold.admission_sha256,
   hold.state,hold.revision::text,p_claim_id::text,reconciliation_fp,census_fp,
   '[]'::jsonb)::text INTO request_payload;
 request_fp:='sha256:'||encode(sha256(convert_to(replace(request_payload,' ',''),'UTF8')),'hex');
 -- terminal_fingerprint: manual concat, no space-stripping (0096 deliberately preserves free-text
 -- key_version verbatim here).
 terminal_payload:='['||to_json(request_fp)::text||','||to_json('VERIFIED_ZERO'::text)::text||','||
  to_json((0::numeric*1000000000000)::numeric(38,0)::text)::text||','||
  to_json(evidence_fp)::text||','||to_json(enrollment.authority_id::text)::text||','||
  to_json(enrollment.generation::text)::text||','||to_json(enrollment.key_version)::text||']';
 terminal_fp:='sha256:'||encode(sha256(convert_to(terminal_payload,'UTF8')),'hex');
 -- Single INSERT, every field final — `guard_terminal_evidence` refuses any later UPDATE.
 INSERT INTO sbam.financial_terminal_resolutions(id,financial_account_id,budget_id,
  reservation_id,dispatch_id,invocation_id,expected_reservation_state,dispatch_fingerprint,
  expected_reservation_revision,expected_budget_revision,claim_id,operation_id,authority_id,
  enrollment_generation,key_version,status,actual_total,request_fingerprint,terminal_fingerprint,
  evidence_sha256,reconciliation_sha256,census_sha256,census_count,verified_at,valid_until,
  recorded_at)
 VALUES(resolution_id,p_account_id,budget.id,p_reservation_id,hold.dispatch_id,inv.id,hold.state,
  dispatch_fp,hold.revision,budget.revision,p_claim_id,p_operation_id,enrollment.authority_id,
  enrollment.generation,enrollment.key_version,'VERIFIED_ZERO',0,request_fp,terminal_fp,
  evidence_fp,reconciliation_fp,census_fp,census_count,now_ts,valid_until_ts,now_ts);
 -- Child rows: same closure/reconciliation logic as the census CTE above, re-evaluated (not
 -- reused across statements — PL/pgSQL has no cross-statement CTE) against the same snapshot
 -- window; the inherited race this shares with the parent computation is in the module docstring.
 INSERT INTO sbam.financial_resolution_attempts(resolution_id,attempt_id,ordinal,attempt_revision,
  request_sha256,reservation_id,reservation_revision,claim_id,closure,reconciliation_sha256)
 SELECT resolution_id,a.id,a.ordinal,a.transition_version,a.request_sha256,
  a.financial_reservation_id,h2.revision,a.claim_id,
  CASE WHEN a.state IN ('REFUSED','CANCELLED') AND a.claim_id IS NULL
   AND (h2.id IS NULL OR h2.state='RELEASED') THEN 'VERIFIED_UNSENT'
  ELSE 'VERIFIED_ZERO' END,
  CASE WHEN a.id=att0.id THEN reconciliation_fp
  ELSE 'sha256:'||encode(sha256(convert_to(jsonb_build_array(
   'bam.finance-settle-sibling-reconciliation/v1',resolution_id,a.id)::text,'UTF8')),'hex')
  END
 FROM sbam.admission_attempts a
 LEFT JOIN sbam.financial_reservations h2 ON h2.id=a.financial_reservation_id
 WHERE a.invocation_id=inv.id;
 -- `apply_terminal_v1` (0096, already live): reservation/budget CAS, financial_budget_events
 -- RESOLVE row, outbox row, audit row — all in this same transaction.
 PERFORM bam_finance.apply_terminal_v1(resolution_id);
 RETURN QUERY SELECT 'applied'::text,p_reservation_id,hold.revision+1,budget.revision+1;
EXCEPTION WHEN unique_violation OR check_violation OR foreign_key_violation
 OR numeric_value_out_of_range OR no_data_found OR too_many_rows THEN
 RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
END $$;
ALTER FUNCTION bam_finance.settle_v1(uuid,text,uuid,uuid,uuid,text) OWNER TO bam_finance_owner;
REVOKE ALL ON FUNCTION bam_finance.settle_v1(uuid,text,uuid,uuid,uuid,text) FROM PUBLIC;
"""


def settle_ddl() -> tuple[str, ...]:
    """Maintenance install (run by `tenancy.provisioning.install_finance_terminal_settlement`, by
    the schema owner, ON TOP OF `install_finance_authority` — `bam_finance_owner` must already
    exist). Deliberately installs ZERO EXECUTE grantees for `settle_v1` itself: wiring a production
    caller is the same separately held gate `reserve_ddl()` already documents. Grants only what
    `settle_v1` and the 0096 functions it calls (`apply_terminal_v1`, and, transitively,
    `validate_resolution_v1` — neither is `SECURITY DEFINER`, so both execute under
    `bam_finance_owner`'s own privileges, same as every trigger they fire) actually touch.
    """
    return (
        # Lock-only (`FOR SHARE`/`FOR UPDATE` re-reads by this routine and by `validate_resolution_v1`
        # itself): PostgreSQL's row-locking ACL check needs UPDATE privilege present even though
        # this routine never writes a column here — same convention `reserve_ddl()` uses for
        # `financial_accounts`. This routine never creates or retires an enrollment (by design); the
        # grant exists only so the read-lock itself is permitted, not to imply write access.
        f"GRANT SELECT, UPDATE(retired_at) ON sbam.financial_verifier_enrollments TO {OWNER}",
        f"GRANT SELECT, INSERT ON sbam.financial_terminal_resolutions TO {OWNER}",
        f"GRANT SELECT, INSERT ON sbam.financial_resolution_attempts TO {OWNER}",
        f"GRANT SELECT ON sbam.financial_resolution_effects TO {OWNER}",
        f"GRANT SELECT, INSERT ON sbam.financial_resolution_outbox TO {OWNER}",
        f"GRANT INSERT ON sbam.audit_log TO {OWNER}",
        f"GRANT SELECT ON sbam.admission_invocations TO {OWNER}",
        f"GRANT SELECT ON sbam.admission_attempts TO {OWNER}",
        f"GRANT EXECUTE ON FUNCTION bam_finance.apply_terminal_v1(uuid) TO {OWNER}",
        f"GRANT EXECUTE ON FUNCTION bam_finance.validate_resolution_v1(uuid,boolean) TO {OWNER}",
        SETTLE_SQL,
    )
