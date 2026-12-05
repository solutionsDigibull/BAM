# Next D10 slice: financial reservations (implementation proposal)

Status: contract candidate for local schema-owner review, not implemented or activated.
Existing PostgreSQL/co-located authority topology is unchanged. Revision0094 was requested
from integration owner49eb21 and remains unconfirmed; no DDL or model discovery is added here.
Do not publish private revision numbers or modify the preserved expense ledger.

## Bounded first implementation

Implement an account/currency financial exposure guard, not customer usage, billing or a
general entitlement engine. Existing tenant/project/run LLM limits remain separate legacy
controls until an approved coordinated cutover. Their expiring llm_budget_reservations must
not be adopted as proof that a provider liability ended. No destructive backfill or purge.

The initial financial guard is cumulative with no automatic calendar reset. It covers known
net expense plus retained outstanding reservations on that provider financial account and
currency. A separate per-period policy may add constraints later; it must carry outstanding
unknown exposure across rollover and cannot replace the cumulative risk guard. Currency
conversion, customer prices and unreviewed policy resets are excluded.

Three proposed owner-only relations, no runtime grants or default financial budgets:

| Relation | Exact ownership/key shape | Important fields/constraints |
|---|---|---|
| financial_budgets | UUID PK; UNIQUE(financial_account_id,currency); account RESTRICT FK | cap NUMERIC(28,12)>=0; net_expense signed NUMERIC(38,12); held NUMERIC(38,12)>=0; policy fingerprint, revision>=1, created/updated UTC |
| financial_reservations | UUID PK; globally UNIQUE(dispatch_id); RESTRICT budget and dispatch_price_bindings FKs; nullable tenant RESTRICT FK | immutable account/currency/attribution copied from original dispatch binding; reserved NUMERIC(28,12)>=0; HELD/CLAIMED/UNCERTAIN/SETTLED/RELEASED; revision, captured price/policy hashes, claim identity, admission/claim/uncertain/closed timestamps |
| financial_budget_events | UUID PK; account/budget FK; nullable reservation FK; optional immutable expense_postings FK | immutable event kind, request identity, prior/next state and revision, signed held/expense deltas, canonical fingerprint/evidence reference and recorded time; unique reservation+transition sequence, unique budget+source posting for expense application |

Global budget/events are financial authority, not tenant-visible records. A reservation's
nullable tenant is an explicit platform case, never a wildcard or fake platform tenant.
Project/user/run attribution remains in the existing immutable dispatch snapshot; it grants
no actor access. Validate the reservation budget/account/currency against the original
dispatch and its retained price version under the parent guards. Do not add duplicate
wire/policy types or change existing financial identity, ledger correction or quarantine.

New indexes: reservation(budget,state,id), reservation(tenant,admitted_at,id), unique dispatch;
events(budget,recorded_at,id), unique reservation sequence, unique budget/source posting and
unique command action identity. No partitioning until measured need. Event identities and
evidence are retained through reconciliation/financial holds; no generic TTL or truncate.

## Serialization and current exposure

Every operation owns one caller Session/root and declares the strongest financial locks
upfront: C0 then applicable R0 authority, R1 FinancialAccount FOR UPDATE, budget FOR UPDATE,
then Tenant/Project/grants/session/source/domain in the approved order. No lock upgrade,
parent reacquisition or RPC under SQL locks. Sorted canonical account/budget order for any
future multi-account command. Acquire finance parents before entering a joined business
savepoint or calling inbox effects; the complete old/new writer graph remains an acceptance
gate. This contract supplies no replacement human/session authorization.

Existing ExpenseRepository.submit acquires FinancialAccount SHARE before economic event
mutation. Account UPDATE at financial admission therefore excludes participating expense
writers while admission reconciles all accepted, unapplied postings for that account. The
financial event's unique budget/posting key is the durable consumer receipt, including
platform expenses; do not force them through the tenant-only consumer_receipts table.

Apply each posting's signed delta exactly once, never its latest event net_amount as a new
charge. Include unmatched/provider-external expenses in known account spend. Read canonical
posting/receipt evidence through the same retained-source invariants as expense_source;
support platform scope explicitly in this separate finance reader. No claimed ExpenseResult,
raw transport ID or equal amount is authoritative source proof.

Reconciliation must prove there is no unapplied accepted posting before admitting new work.
Use bounded work and fail closed with PROJECTION_BACKLOG if a backlog cannot be fully drained
within the transaction budget. Never read only the first batch and admit against a stale
projection. Preserve actual facts even when they exceed the cap; flag over-exposure and deny
new reservations rather than reject a real invoice or erase spend.

Admission checks net_expense+held+requested<=cap using exact integer-scaled arithmetic and
fresh values after waits; missing budget/policy/price/bound denies. CAS revisions and unique
dispatch/request keys arbitrate replay. Changed scope, amount or policy for an existing
dispatch conflicts/quarantines; it does not reserve again. Policy/limit creation and changes
need the existing approved administrative intent path; no enabled creation/adjustment command
or default unlimited fallback is part of the first slice.

## Dispatch, uncertainty and settlement

HELD is committed with the original dispatch intent/audit/outbox. A dispatcher takes the
same reservation guard and commits CLAIMED before any RPC. Cancellation can release only
HELD under that guard. A claimant that already won may emit an in-flight RPC; cancellation,
worker lease expiry, timeout, network error or missing ACK cannot assert that nothing ran.
CLAIMED/UNCERTAIN retain the full outstanding reservation without a TTL refund.

Expense application and hold release are distinct. Posting a partial/reported cost does
not by itself prove the invocation/retry family finished. First apply its actual signed
delta; keep the hold unless an exact terminal resolution binds the immutable dispatch,
all relevant provider attempts/source identities and coverage, reservation revision and
generation. The real resolver/verifier and immutable evidence custody must be supplied and
reviewed; do not replace them with a caller boolean. Until then, automated post-claim release
stays disabled. Ambiguous or unmatched settlements retain exposure and enter reconciliation.

A verified final zero-cost result is recorded explicitly; unknown cost is not zero. Later
ledger corrections/credits adjust known expense once without resurrecting or re-releasing
the old hold. Source ExpensePosting identity is separate from observation revision and queue
delivery UUID. Unknown commit re-reads retained event/receipt state before retry/ACK.

This is an admission guard against declared exposure, not a guarantee that a provider cannot
charge more. Price completeness, retry/model/token/compute bounds and provider-side limits
must be proved for any stronger risk claim. Actual overrun remains recorded. No spending
or customer billing activation is implied by passing synthetic SQL tests.

## Required acceptance before integration/activation

1. Model/DDL equality, one coordinated head, empty roundtrip; nonempty downgrade/dependency
   refusal; default ACL/target collision/busy-parent atomic refusal; no automatic row repair.
2. Actual restricted-role negatives for both tenant and platform financial sources; global
   private roles cannot grant tenant command access or expose account credentials.
3. Barrier tests: two admissions cannot over-reserve; ledger commit racing admission is
   included or waits; projection backlog never permits stale admission; known overrun remains.
4. Exact dispatch replay, changed attribution/policy/amount conflict and missing-budget denial;
   joined late denial/savepoint rollback removes hold/projection/audit/outbox atomically.
5. Claim versus cancel serialization; stale claim, expiry, crash and lost ACK retain exposure;
   terminal resolver absent refuses release; no RPC under the guards.
6. Ledger corroboration and correction/credit sequences; platform/unmatched expenses counted;
   duplicate/out-of-order consumer recovery and UNKNOWN commit never double apply/refund.
7. Per-account/currency numerical limits and independent policy changes; no floating point,
   implicit FX, hidden period reset or customer charge; all transition events immutable.
8. Isolated outbound-disabled recovery from an older SQL snapshot plus external high-water,
   deletion/revocation and provider reconciliation. Custody/real restore/cutover remain hosted
   or explicitly authorized activation gates, not fabricated by the new tables.
