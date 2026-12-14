# Finance authority CONTRACT (RED, reviewed once — conforming finance writers pre-authorized)

Status: **POSTED (RED reviewer a37f03, 2026-12-12).** Baseline `integration/local-20261211` @ `b5106980`,
head `0113`. Foundation migrations (frozen DDL, no runtime grants yet): `0094_financial_reservations`
(financial_budgets / financial_reservations / financial_budget_events + guard fns),
`0095_llm_admission_foundation` (single-admission identity/quota), `0096_terminal_finance_resolution`
(financial_verifier_enrollments / financial_resolution_conflicts / terminal receipts).

Purpose: define the authority boundary + required routine shape for the **R-finance write path** so that,
when a finance writer gains its first production caller, it conforms to this contract and lands as **AMBER**
— WITHOUT a per-writer RED round. Mirrors the `authority(9)` flow and the implementation-pattern spec
(`writer-migration-patterns.md`). The canonical routine template is `db/auth_admission_sql.py::admit_session_v1`.

## The 7 financial writers (builder 10e850 classification, RED-ACCEPTED)
`accounting/ledger/repository.py::submit` + `::_conflict`; `financial_reservations` (LlmBudgetReservation)
`::reserve` + `::transition` + `::_append`; `metering/repository.py::ingest` + `::_quarantine`.
They are **authority-bearing finance primitives with ZERO production callers today** (only unit tests
reference them). They are NOT `exempt` (they ARE the R-finance write path) and MUST NOT be migrated by
reclassification. **HOLD POLICY:** each stays `unmigrated`/RED until BOTH (a) this contract is posted
(now) AND (b) its first production caller lands; at that point it is migrated to conform to §3 below, and
**any new SECURITY DEFINER finance routine / grant / RLS is RED** — the builder sends the DDL (like item B).

## 1. Where finance sits in the lock protocol (R-finance, beyond R0–R5)
R0/R1 (central identity: issuer/principal/family) are taken FIRST by the reviewed `hold_central_v1` +
`admission_capture_v1` routines (the restricted COMMAND login has no privilege on the global central
tables). R2–R5 (tenant→project→user/grants→session lease) are the `TARGET-LOCK-PROTOCOL`. **Finance adds a
further ring, taken AFTER R0–R5 and in a fixed order:**
`R6 financial_account/budget → R7 reservation/admission → R8 ledger/metering event → R9 terminal
settlement/resolution`. Every finance lock is taken in this order; a reservation never locks the ledger
before the budget. No lock upgrade (declare `FOR NO KEY UPDATE` on the budget/account rows a writer changes).

## 2. Finance-specific security invariants (non-negotiable)
F1. **Dedicated finance session, never the browser request session.** Finance writers run on a clean,
    dedicated finance principal/transaction (`ingest` refuses a dirty session; `submit` refuses an open
    transaction). The browser COMMAND principal never writes finance rows directly.
F2. **Economic truth is resolved BEFORE any finance lock, and no network under the locks.** `ingest`/`submit`
    resolve immutable dispatch/source lineage + actual economic truth first; "no RPC/tenant-database scan is
    allowed under producer locks." Locks are held only for the short, SQL-only transaction (as in the write
    guard). External provider/billing calls happen OUTSIDE the lock (§4).
F3. **Source/producer identity, not browser claims.** Metering `ingest` is authenticated by the immutable
    `producer_id` (the source), re-checked under the lock; a mismatch refuses. The authority binds to the
    dispatch/source lineage, never to a current browser token's claims.
F4. **Overspend is impossible under concurrency.** `reserve` re-reads `recorded spend + live (unexpired)
    reservations + amount` vs the build/project/tenant caps **under the budget lock** (today a tenant
    advisory xact lock; the migrated routine serializes on the budget row `FOR UPDATE`). A cap check against a
    stale read can NEVER authorize a reservation. Two concurrent reserves against the same budget serialize.
F5. **Tenant fence.** Every finance row is tenant-bound; no cross-tenant budget read, reservation, charge,
    metering, or settlement. Enforced by RLS + the finance principal, re-read under the R6 lock.

## 3. Required finance routine shape (SECURITY DEFINER; copy `admit_session_v1`)
A production-wired finance write is a `bam_finance.<op>_v1` SECURITY DEFINER routine:
`LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp`, `OWNER TO` the finance
owner role, `REVOKE ALL … FROM PUBLIC`, **exact column-level grants only** (`SELECT`, `INSERT`,
`UPDATE(<named cols>)`) to the finance owner — no caller roles, no install side effects. It must:
- validate ALL inputs exhaustively and fail with ONE **opaque** error (`ERRCODE 28000`, "finance authority
  unavailable") — never leak which check failed; the `EXCEPTION` handler maps
  unique/check/fk/range/no_data/too_many_rows to the same opaque refuse;
- take R0–R5 (already held / re-verified) then R6→R9 in order, re-reading every guarded fact UNDER its lock;
- apply clock discipline (reject if `now` is past the identity receipt / source validity; re-check after the
  mutation so nothing commits past expiry);
- write the business row **+** the `audit_log` row **+** the finance `*_operations` receipt in the SAME
  transaction (the DB claim, §4), keyed by the economic idempotency key (§4).

## 4. Database CLAIM vs external-effect idempotency (keep them distinct — do NOT conflate)
- The finance **DB claim** (the reservation / ledger entry / metering observation / settlement receipt) is
  committed exactly once, keyed by its **economic key**: `financial_reservations.dispatch_id` (UNIQUE),
  `accounting` `economic_key` (+ `source_generation`), the metering observation key. This claim is the
  authority fact; it is idempotent on its own key within the one transaction.
- The **external effect** (the LLM provider dispatch, the billing/export, the Temporal signal) is a SEPARATE,
  commit-first side effect (A-03): the DB claim commits FIRST, the external effect is sent after, outside the
  lock, exactly-once via its own claim (`sow/approve.py::_claim` shape); terminal settlement
  (`0096`) reconciles the ACTUAL provider cost against the reservation. **Never** use external-effect
  idempotency to stand in for the DB claim, or vice-versa: a replayed request must not re-dispatch the
  provider, and a retried provider delivery must not create a second DB charge.

## 5. Identical-request REPLAY vs conflicting KEY REUSE (never double-charge, never silently accept)
Mirror `admit_session_v1`'s operation arbitration exactly, on the economic key:
- **Replay** = same economic key **and** same request fingerprint (hash of the economic inputs) ⇒ return the
  **prior receipt** unchanged; no new charge, no budget touched, no new audit ALLOW. A historical receipt is
  never a fresh authorization.
- **Conflict** = same economic key **with a different fingerprint** (the amount / source / account changed) ⇒
  **refuse** opaquely (reservation → deny; ledger → `_conflict` row; metering → `_quarantine` with reason).
  A reused key must never silently accept a mutated charge.

## 6. Mandatory acceptance tests (positive + negative + concurrency) before any finance delta
- **positive:** authorized finance op within budget ⇒ exactly one claim row + one `audit_log` + one receipt.
- **negative:** over-cap reserve ⇒ 0 rows, refuse; wrong `producer_id` ⇒ refuse; cross-tenant budget/charge ⇒
  refuse, 0 rows; dirty/open session ⇒ refuse; stale-read cap ⇒ refuse.
- **concurrency / claim integrity:** two concurrent reserves against one budget ⇒ at most the cap is held,
  never overspend (serialize on the budget row); replay of the same economic key ⇒ one charge only; same key
  + changed fingerprint ⇒ refuse (no double-charge, no silent mutation); provider-redelivery ⇒ no second
  DB charge.
- Run on the routed PG gate; evidence under `.workspace/evidence/`.

## 7. What stays RED (route to a37f03)
Every NEW `bam_finance.*` SECURITY DEFINER routine, grant/EXECUTE/exposure change, or RLS policy (each
finance writer's first wiring brings its routine DDL to RED, same as item B). A change to any invariant
F1–F5 or §4/§5. A new finance authority boundary (admission gateway, quota authority, provider
verification, reconciliation, terminal settlement) beyond what `0094/0095/0096` froze. A finance write that
only CALLS an already-reviewed finance routine and adds no grant is AMBER.

## 8. Boundaries
Existing architecture + engineering standards preserved; local-only — no remote push, no live DB, no
destructive cleanup. A finance migration that weakens the tenant fence, the overspend guard, the
claim/external-effect separation, or the replay/conflict distinction is rejected on sight.

## 9. Amendment 2026-12-14: develop/test vs. activate are separate gates (owner-authorized)
The HOLD POLICY in the "7 financial writers" section above reads as a single gate ("each stays
`unmigrated`/RED until ... its first production caller lands"), which could be read as forbidding any
construction of the routine before a caller exists. The owner clarified directly (not a reviewer relay)
that this conflated two different things, and split them:
- **Developing and independently testing finance-authority functionality** — AUTHORIZED NOW, does not
  require a production caller to exist first.
- **Integrating independently reviewed implementation** (wiring a caller to call it) — requires the
  routine to have passed RED review, same as any other finance writer's first wiring (§7).
- **Activating production financial writers** (a real caller actually calling it in production) —
  remains gated; HOLD POLICY's original intent (no live financial authority without a demonstrated,
  reviewed caller) is unchanged for this step.

`reserve_v1`/`transition_v1` (ports `financial_reservations::reserve`/`::transition`;
`accounting/ledger::submit`/`metering::ingest` not started) were built and independently RED-reviewed
under this clarification: `server/api/sbam_api/financial_reservations/reserve_security_sql.py`,
installed via `tenancy/provisioning.py::install_finance_authority`, zero EXECUTE grantees, 11/11 PG
tests passing against the real fixture (concurrency, overspend, replay, state-machine transitions —
`server/tests/unit/test_finance_reserve_authority_postgres.py`). Reviewed and accepted
2026-12-14 (reviewer session `769755`). No production caller is wired; that remains the separate,
still-gated step, tracked in `finance-caller-integration-plan.md`.

**Integration plan and acceptance tests (2026-12-14, tester session `c8d6ab`, investigation only, no
caller wired):** confirmed item C of `finance-caller-integration-plan.md` (a concrete `AdmissionGateway`
implementation) is still the only open gap — `workers/sbam_workers/llm/client.py:525` still calls the
old `llm_budget_reservations` path via `store.py`, and `workers/sbam_workers/llm/admission_adapter.py::
WorkerAdmissionAdapter` (the call surface, already built) has zero concrete gateway implementations
anywhere. The real wiring sequence a future gateway needs: `prepare` (replay/ready/denied via
`DispatchRequest.fingerprint()`, the same economic key `reserve_v1`'s replay logic already uses) →
`admit` (calls `reserve_v1`; the routine's opaque `28000` refusal must be caught and translated to the
Protocol's typed `DENIED`, never left to surface as an uncaught `AdmissionUnavailableError`) → `claim`
(bounded WON receipt in the same transaction window as admit) → send → `publish` (calls `transition_v1`
as its own guarded commit, settlement is not folded into admission) → on any failure after a successful
send, `uncertain` must durably retain the reservation pending reconciliation, never silently release it.
Ten caller-contract acceptance tests (t01-t10: happy path, replay-skips-send, over-cap denial, lost
claim race, send failure, post-send publish failure, stale claim, no silent fallback to the legacy path,
cross-request attribution mismatch, single-use enforcement) are specified and exercisable today against
a fake gateway, independent of a real gateway or DB — full detail in Imbo message history
(tester `c8d6ab` → builder, 2026-12-14); not yet written as committed test files. No production caller
is wired this round; this satisfies "prepare their integration plan and acceptance tests," not
activation.

`reconcile()` (apply pending `expense_postings` before admission) was deliberately NOT ported in this
slice; `reserve_v1` refuses over any unreconciled backlog instead (strictly more conservative). The
fingerprint used for operation-replay inside the routed routine is a SQL-native hash (fixed-position
JSON array, amount cast through a fixed `numeric(28,12)` typmod before hashing), not the non-routed
path's RFC 8785 canonical-JSON hash — RFC 8785 has no PL/pgSQL implementation. This is a documented,
reviewed divergence specific to the routed path, not a silent inconsistency.

**Open item, not resolved:** `db/routine_registry.py`'s drift-detection registry only scans
`bam_auth`/`bam_platform` (its `_FUNCTION` regex is anchored `bam_(?:auth|platform)`); `bam_finance`
is not covered, so a drift in `reserve_v1`/`transition_v1` after install would not be caught by it today.
Widening that regex is itself a change to an already-reviewed security mechanism, so it is left for the
reviewer to accept rather than done unilaterally here.

## 10. Amendment 2026-12-15: `settle_v1` built and RED-accepted; activation split, with a named gate

`bam_finance.settle_v1` (`financial_reservations/settle_security_sql.py`) was built and independently
RED-reviewed under the §9 develop/test authorization: constructs a conforming
`financial_terminal_resolutions` receipt and calls the already-live `apply_terminal_v1` (migration 0096),
`VERIFIED_ZERO`/`actual_total=0` ONLY — see its own module docstring for the full scope cut. Zero EXECUTE
grantees, 3/3 PG tests passing (`test_finance_terminal_settlement_postgres.py`). Reviewed and accepted
2026-12-15 (reviewer session `769755`).

**NAMED, BLOCKING PRECONDITION (not a footnote — the next person building the activation step must not
miss this):** `publish`/settlement MUST NOT be wired to `settle_v1` for real production traffic until
ledger/metering (`accounting::submit`/`metering::ingest`, the contract's "second/third wiring", §1 sibling
writers) exist with real callers. Nothing today ever writes `expense_events`, so `settle_v1`'s own
over-real-expense refusal can never trigger in production as the system stands — every real call, however
expensive, would settle as `VERIFIED_ZERO`, silently undercounting real spend as $0 in
`financial_budgets.net_expense`. This is a genuine financial-integrity failure, not an acceptable interim
limitation, found 2026-12-15 while scoping the activation step (builder → reviewer `769755`, confirmed).

**Activation scope, as agreed 2026-12-15:** split into (a) reserve/claim cutover (`client.py:525`'s
`budget.reserve` replaced by the gateway's `admit`/`claim`, a real hard-cap enforcement path) and
(b) publish/settle, which stays on the OLD `budget.note()/record()` cost-tracking path and is NOT wired to
`settle_v1` for real traffic until the precondition above is satisfied. Per §9's own three-gate split,
(a)'s CODE (executor, gateway wiring, the new finance-principal LOGIN group's EXECUTE grant DDL) is RED
and lands on an isolated branch same as every finance item tonight; applying that grant or seeding any
real `financial_accounts`/price data against a live deployment remains gated on the owner's own direct
go-ahead, separate from RED review (§9's own wording: this gate "was set by the owner directly, not a
reviewer relay").

**Open item, found while scoping (a), not yet resolved:** `transition_v1` only supports `CANCEL` from
`HELD` (`reserve_security_sql.py` — `ELSIF p_kind='CANCEL' AND reservation.state='HELD'`); there is no
DB-level path to release a `CLAIMED` reservation back to its budget except through `apply_terminal_v1`
(called only by `settle_v1`). If (a) ships while (b) stays deferred, every real claimed call leaves a
reservation permanently `CLAIMED` — held budget with no release path — since nothing ever settles it.
This needs a resolution before (a) is wired, not just before (b) is: see Imbo history (builder →
reviewer `769755`, 2026-12-15) for the options under discussion.

**Second NAMED, BLOCKING PRECONDITION, found while building (a)'s client.py wiring (not yet
resolved):** `reserve_v1` hard-requires a pre-existing `dispatch_price_bindings` row for the
`dispatch_id` being admitted (`SELECT ... INTO dispatch FROM sbam.dispatch_price_bindings d WHERE
d.attempt_id=p_dispatch_id; IF NOT FOUND ... THEN RAISE`), which in turn requires a matching
`usage_price_versions` catalog row. Confirmed by grep: nothing under `workers/` calls
`PriceCatalog.publish()`/`.capture_dispatch()` anywhere — the legacy `budget.cost_of()` prices a
call from the flat `llm_price_usd_per_mtok` settings dict, never touching the price-catalog tables.
No migration seeds `usage_price_versions` either. So as the system stands, this lookup is
guaranteed NOT FOUND for every real dispatch, and since `admit()`'s DENIED/UNKNOWN path fails
closed (the gateway's own stated "never permission to send" philosophy — real overspend
enforcement has to, or it isn't a hard cap), wiring (a) and flipping `finance_gateway_enabled` on,
even with the LOGIN grant applied and a real `finance_account_id` set, would refuse 100% of real
LLM calls. Not a soft risk: an outage.

`PriceCatalog.publish()`/`.capture_dispatch()` were read directly (`accounting/repository.py`)
before concluding this: `publish()` needs a real `FinancialAccount` row and a properly validated
`PriceVersion` with real `effective_from`/`effective_until`; `capture_dispatch()` needs an
`authority` resolver that validates dispatch lineage before any locks. This is a genuine,
owner/admin-driven price-publishing mechanism — reviewer-confirmed (2026-12-15) that synthesizing
it ad hoc from a flat settings dict inside `client.py`'s request path would be bolting a
wrong-shaped workaround onto a real authority boundary, so it is correctly out of bounds for this
slice. (a)'s code (settings, `HoldPolicy`, `DispatchRequest` construction, the admit/release wiring
itself) is built and fixture-tested regardless, per §9's three-gate split — this precondition gates
activation, not development. Resolving it (who publishes real prices, and when `capture_dispatch`
runs relative to a dispatch) is real, separate, owner-driven scope, same business-decision shape
as Q7 (pricing/account data) in §9.
