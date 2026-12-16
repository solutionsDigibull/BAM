"""Finance authority SQL: `bam_finance.state_v1` (RED candidate).

DRAFT for independent review — not installed by anything yet. See
`docs/security/finance-execution-login-red-packet.md` for the review packet (why this exists, the
alternative considered and rejected, open items).

A caller needs the current budget revision and (if one exists) the current reservation state/
revision/claim_id BEFORE calling `reserve_v1`/`transition_v1` (both take the caller's best-known
revision as a CAS input, already RED-accepted in `finance_gateway.py`'s `admit`/`claim`/`release`).
Reviewer direction 2026-12-15: a dedicated read routine, not a column-scoped grant on
`financial_budgets`/`financial_reservations` directly — every other caller-facing surface in
`bam_finance` is a routine, never a raw table grant, and this keeps that one shape.

Purely informational: no lock, no row version held across the caller's subsequent call.
`reserve_v1`/`transition_v1` re-validate and lock fresh when actually invoked (same tolerance the
RED-accepted `release()` bounded retry already relies on for its own revision race) — a result
that is stale by the time the caller acts on it is a normal, already-handled refusal
(`FinanceRefused`), not a correctness gap introduced by this routine.

Owned by the EXISTING `bam_finance_owner` role (`reserve_security_sql.OWNER`), installed on top of
`install_finance_authority` (same precondition as `settle_v1`). No new table grant: `reserve_ddl()`
already grants `bam_finance_owner` SELECT on both `financial_budgets` and `financial_reservations`
(as part of its SELECT,UPDATE(...) grants) — this routine only adds the FUNCTION itself.
"""

OWNER = "bam_finance_owner"

STATE_SIGNATURE = "bam_finance.state_v1(uuid,text,uuid)"
SIGNATURES = (STATE_SIGNATURE,)

STATE_SQL = r"""
CREATE FUNCTION bam_finance.state_v1(p_account_id uuid, p_currency text, p_reservation_id uuid)
RETURNS TABLE(budget_revision bigint, reservation_state text, reservation_revision bigint,
 claim_id uuid)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
 budget record; reservation record;
BEGIN
 IF p_account_id IS NULL OR p_currency IS NULL OR p_currency !~ '^[A-Z]{3}$'
  OR p_reservation_id IS NULL OR p_reservation_id='00000000-0000-0000-0000-000000000000'::uuid THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 SELECT b.* INTO budget FROM sbam.financial_budgets b
  WHERE b.financial_account_id=p_account_id AND b.currency=p_currency;
 IF NOT FOUND THEN
  RAISE EXCEPTION 'finance authority unavailable' USING ERRCODE='28000';
 END IF;
 SELECT r.* INTO reservation FROM sbam.financial_reservations r WHERE r.id=p_reservation_id;
 IF NOT FOUND THEN
  RETURN QUERY SELECT budget.revision, NULL::text, NULL::bigint, NULL::uuid;
  RETURN;
 END IF;
 RETURN QUERY SELECT budget.revision, reservation.state::text, reservation.revision,
  reservation.claim_id;
END;
$$;
ALTER FUNCTION bam_finance.state_v1(uuid,text,uuid) OWNER TO bam_finance_owner;
REVOKE ALL ON FUNCTION bam_finance.state_v1(uuid,text,uuid) FROM PUBLIC;
"""


def state_ddl() -> tuple[str, ...]:
    """Maintenance install, run ON TOP OF `install_finance_authority` (`bam_finance_owner` must
    already exist — same precondition as `install_finance_terminal_settlement`). Zero EXECUTE
    grantees installed here: wiring a production caller is the separate, held activation gate."""
    return (STATE_SQL,)
