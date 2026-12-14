# Finance-execution LOGIN: RED packet (draft, not accepted, not applied)

DDL only — this packet creates nothing, grants nothing, and is not called by any provisioning
function, migration or test. It exists so the reviewer and the owner can evaluate the exact grant
surface before anything is applied to a real cluster. See
`docs/security/finance-authority-contract.md` §9/§10 for the three-gate split this sits under
(develop/test vs. integrate-a-caller vs. activate-in-production) and
`docs/security/integration-status.md`'s finance-gateway row for current status.

## 1. What it is

A new, narrowly-scoped LOGIN role for the admit/claim reserve-cutover slice
(`workers/sbam_workers/llm/finance_executor.py` → `client.py`, not yet wired). Distinct from the
four existing `PrincipalPurpose` groups (`READ`/`JOB`/`COMMAND`/`PRIVATE`,
`api/sbam_api/tenancy/principal_sessions.py`/`provisioning.py`) and NOT widened onto the general
JOB principal every worker activity already uses (`core/job_command.run_job_activity` →
`sessions.for_tenant(tenant_id, PrincipalPurpose.JOB)`) — reviewer Q3, confirmed 2026-12-15.

A single, shared login, not per-tenant. `reserve_v1`/`transition_v1`/`settle_v1` are all `SECURITY
DEFINER` and enforce tenant isolation internally (explicit joins against the account/budget row),
not via RLS on the calling role — unlike the per-tenant fixed-LOGIN pattern `principal_sessions.py`
implements for the four `PrincipalPurpose`s, which exists because THOSE routines rely on
role-scoped RLS. No RLS dependency here, so no per-tenant role is needed.

## 2. Grant surface

```sql
CREATE ROLE bam_finance_execution LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE
  NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 48 PASSWORD '<generated, not this literal>';

-- EXECUTE only on exactly these four routines (reviewer Q3: "narrowest EXECUTE scope ... not
-- widened onto the general JOB principal"). Nothing else in bam_finance — no table grant at all.
GRANT USAGE ON SCHEMA bam_finance TO bam_finance_execution;
GRANT EXECUTE ON FUNCTION bam_finance.state_v1(uuid,text,uuid)
  TO bam_finance_execution;
GRANT EXECUTE ON FUNCTION bam_finance.reserve_v1(uuid,text,uuid,uuid,numeric,uuid,bigint)
  TO bam_finance_execution;
GRANT EXECUTE ON FUNCTION bam_finance.transition_v1(uuid,text,uuid,uuid,bigint,bigint,text,uuid)
  TO bam_finance_execution;
GRANT EXECUTE ON FUNCTION bam_finance.settle_v1(uuid,text,uuid,uuid,uuid,text)
  TO bam_finance_execution;
```

Matched 1:1 against `state_security_sql.STATE_SIGNATURE`, `reserve_security_sql.RESERVE_SIGNATURE`/
`TRANSITION_SIGNATURE` and `settle_security_sql.SETTLE_SIGNATURE` (the four function signatures
this grants EXECUTE on) by the structural test this packet adds
(`test_fe_grant_signatures_match_draft_ddl`, §6 — a text match against the Python signature
constants, not a live database).

## 3. The read: a routine, not a column-scoped grant

`FinanceGateway.admit()`/`.release()` (already RED-accepted, `finance_gateway.py`) both call
`self._state(request, currency)` **before** calling `reserve_v1`/`transition_v1`, to read the
current budget/reservation revision the routine's own CAS check needs as an input argument.

This packet originally drafted a column-scoped `SELECT` grant (`SELECT(revision)` on
`financial_budgets`, `SELECT(state, revision, claim_id)` on `financial_reservations`) for this,
mirroring the routines' own column-scoped UPDATE grants. **Reviewer direction 2026-12-15: no.**
Every other caller-facing surface in `bam_finance` is a routine, never a raw table grant —
`financial_budgets`/`financial_reservations` are SECURITY_AUTHORITY tables touched only through
`reserve_v1`/`transition_v1`/`settle_v1`, and 79b8dc hit the identical question for email-policy's
own SECURITY_AUTHORITY tables and landed on dedicated read routines for the same reason. A raw
grant, however narrow, would make the finance-authority surface two different shapes (routines for
writes, grants for reads) instead of one auditable list.

So: `bam_finance.state_v1(account_id, currency, reservation_id) -> (budget_revision,
reservation_state, reservation_revision, claim_id)` (`state_security_sql.py`). Purely informational
— no lock held across the caller's subsequent call, same tolerance the RED-accepted `release()`
bounded retry already relies on for its own revision race. Owned by the existing
`bam_finance_owner` (no new table grant needed: `reserve_ddl()` already grants it SELECT on both
tables); this packet only adds the new FUNCTION's EXECUTE grant to the new LOGIN.

## 4. What this packet does NOT include

- Applying any of the above to a live cluster. No provisioning function calls this DDL.
- Wiring `client.py` to use this login, or to use `SqlFinanceExecutor` at all.
- Rotation, expiry or connection-pooling policy for the login's password — deferred to whoever
  wires the actual connection (`sessionmaker` construction), using whatever secret-management
  convention the rest of `workers/` already follows for its DB credentials.
- Any change to `principal_sessions.py`'s four `PrincipalPurpose`s.

## 5. Open items for the reviewer

- Single shared login (not per-tenant): **confirmed** 2026-12-15 — the routines enforce tenant
  isolation internally (SECURITY DEFINER + explicit joins, no RLS dependency), so a per-tenant role
  would be new, unneeded surface. See §1.
- Connection limit: anchored, not arbitrary, but still an estimate — see below. `docs/runbooks/
  postgres-connection-budget.md` is the one place connection math is kept honest for this cluster
  (it has its own CI check, `make pg-budget`); this packet's number must be added there, and
  `make pg-budget` re-run, before the limit is ever applied to a real cluster.

  The closest existing precedent is `db_routing_connection_budget` (`workers/settings.py`): **8
  connections per worker process** for a dedicated per-tenant LOGIN, as opposed to the shared
  `sbam_app` role workers use in legacy mode. This login is the same shape (a dedicated LOGIN, not
  the shared app role) but NOT per-tenant — one login shared across however many of the 6 worker
  processes end up dispatching LLM calls through `client.py`, which is genuinely unconfirmed: it
  depends on worker-type topology decided at deployment time, not by this packet. Worst case (all 6
  worker processes hold a connection under this login) at the same 8-per-process figure gives
  `6 × 8 = 48`, the number drafted above. If only one worker type ever calls `client.py`'s LLM path,
  the real number is much smaller (as low as 8). **This is a reasoned ceiling, not a measurement —
  flagging explicitly rather than presenting it as sized**, per the reviewer's standing instruction
  not to leave an unsized number looking confident. Revisit once worker topology for this slice is
  decided, and run `make pg-budget` against the real number before applying.

## 6. Tests required before acceptance

- A structural test matching this packet's four EXECUTE signatures 1:1 against
  `state_security_sql`/`reserve_security_sql`/`settle_security_sql`'s own signature constants (text
  match, no live database) — `tests/unit/test_finance_execution_login_draft.py`, added with this
  packet.
- Before this is ever applied: a PG-gate test proving the login can do exactly state()/reserve()/
  transition()/settle() and nothing else (modeled on
  `test_finance_reserve_authority_postgres.py::test_fin_pg01_zero_execute_grantees`'s own style of
  proof, inverted — a positive-grant structural proof instead of a zero-grantee one).
