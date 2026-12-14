# Next D10 slice: financial reservations (implementation proposal)

Status: contract candidate for local schema-owner review, not activated.
Existing PostgreSQL/co-located authority topology is unchanged. Integration owner49eb21
allocated private0094_financial_reservations after0093_accounting_inbox (39823/39873).
This contract preceded its DDL. The later disabled schema/repository implementation is
described below; no runtime grants or admission routing are added.
Do not publish private revision numbers or modify the preserved expense ledger.

## Bounded first implementation

Implement an account/currency financial exposure guard, not customer usage, billing or a
general entitlement engine. Existing tenant/project/run LLM limits remain separate legacy
controls until an approved coordinated cutover. Their expiring llm_budget_reservations must
not be adopted as proof that a provider liability ended. No destructive backfill or purge.

One admission per LLM call: new reservations remain disabled while the existing worker
store.reserve/llm_budget_reservations path is active. The eventual single admission adapter
must choose exactly one backend at the invocation boundary. It combines the retained
project_token_caps token-policy snapshot with tenant/project/build checks and global exposure
in one guarded command; it must not call both old reserve and new reserve sequentially.
project_token_caps remains the token policy source, not another monetary wallet or actual
expense source. Existing llm_calls stays historical usage/estimated spend; actual expense
comes from the verified ledger. Shadow comparison is non-reserving and cannot dispatch.
Retained old in-flight calls drain/reconcile under their original backend before cutover;
old reservations are not copied into new holds or deleted on assumption of zero exposure.

The initial financial guard is cumulative with no automatic calendar reset. It covers known
net expense plus retained outstanding reservations on that provider financial account and
currency. A separate per-period policy may add constraints later; it must carry outstanding
unknown exposure across rollover and cannot replace the cumulative risk guard. Currency
conversion, customer prices and unreviewed policy resets are excluded.

Three proposed owner-only relations, no runtime grants or default financial budgets:

| Relation | Exact ownership/key shape | Important fields/constraints |
|---|---|---|
| financial_budgets | UUID PK; UNIQUE(financial_account_id,currency); account RESTRICT FK | cap NUMERIC(28,12)>=0; net_expense signed NUMERIC(38,12); held NUMERIC(38,12)>=0; immutable policy fingerprint, revision>=1, created UTC |
| financial_reservations | UUID PK; globally UNIQUE(dispatch_id); RESTRICT budget and dispatch_price_bindings FKs; nullable tenant RESTRICT FK | account/currency/attribution derive from exact original dispatch and budget; amount NUMERIC(28,12)>=0; HELD/CLAIMED/UNCERTAIN/RELEASED; revision, admission fingerprint, claim UUID, admitted/changed timestamps |
| financial_budget_events | UUID PK; budget RESTRICT FK; nullable reservation RESTRICT FK; optional immutable expense_postings RESTRICT FK | immutable kind, operation UUID, budget/reservation revision, next state, signed held/expense deltas and resulting totals, fingerprint and recorded time; unique budget/operation, budget/revision, reservation/revision, budget/posting |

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

## Current local implementation boundary

`financial_reservations.exposure` now supplies pure internal immutable snapshots and exact
NUMERIC(28,12) reservation/NUMERIC(38,12) projection math. It implements initial admission,
serialized pre-dispatch claim, uncertainty marking, cancellation of only unclaimed holds,
and signed actual-delta projection without any implicit hold release. Immutable admission
fingerprints retain dispatch/account/currency/attribution/price/policy content across state
changes. Existing Attribution and exact money/canonical helpers are reused.

This is not the persistence adapter: caller-supplied `reconciled` is a projection assertion,
never source proof or actor authorization. `apply_actual_delta` is intentionally not idempotent
alone; durable unique posting events/inbox arbitration must precede it. It does not accept an
ExpenseResult as a verifier. Claim/cancel revisions need real SQL CAS/locks before use. No
post-claim SETTLED/release operation is exposed without the future exact terminal resolver.

Thirty focused cases cover exact cap boundary/stale revisions, scope/policy mismatch, held
and uncertain exposure, claim/cancel/clock lineage, partial actual expense, credit/overrun,
fixed-point numerical limits and small Decimal contexts. The10/100/1000/10000 loops are
sequential logical arithmetic simulations, not SQL workload/tenant fleet or capacity evidence.
Together with the adapter/inbox/joined subset:70PASS3.84s, strict static3files and secret scan.
The later schema and repository qualify the initial SQL path described next. No legacy
worker route or production behavior is changed.

## Disabled durable implementation

`models.py` discovers the three relations through the existing package convention;
`0094_financial_reservations` contains frozen DDL, not imports of application models. Every
parent uses RESTRICT. Known0068 sbam_app default privileges are removed from these tables
within the creating transaction; all other nonowner table/function defaults refuse. No
runtime or PUBLIC grants are supplied. Targets are never adopted. Parent locks use NOWAIT;
empty downgrade has no CASCADE and any retained budget/reservation/event refuses downgrade.

Policy/cap creation is deliberately outside the repository; no default budget is created.
Budget insertion requires a zero projection and revision1; cap/account/currency/policy stay
immutable in this first slice. Adjustments need a later reviewed administrative command.
Reservation insertion validates original dispatch tenant/account/currency; later transitions
can only claim/cancel HELD or mark CLAIMED uncertain, preserving immutable binding/amount.
No SETTLED transition is exposed without the missing terminal provider resolver.

Events are append-only, unique per operation and budget revision, with predecessor and exact
delta/after-total checks. EXPENSE must bind an accepted posting of the budget's account and
currency plus its original receipt. ADMIT must include all currently accepted expenses and
fit the cap. Deferred checks require latest budget/reservation events and equality of held
projection to all outstanding holds before commit; raw projection edits without evidence
cannot commit. These constraints do not authenticate a malicious DB owner or permit raw
runtime financial DML. Actual financial role/command privileges remain a separate gate.

`FinancialExposureRepository.acquire` owns R1 account UPDATE then budget UPDATE on the exact
caller connection/root, before tenant guards or business savepoints. It never creates or
commits a root. `reconcile` verifies accepted source fingerprints/receipts and applies each
posting once; it refuses a backlog larger than the bounded limit before partially applying
that batch. Cap admission reconciles before comparing actual+held+requested. Repository
claim/cancel/uncertain and budget events share one caller transaction. Exact historical
operation replay returns REPLAY, not current human authorization or permission to dispatch.
Changed operation content, stale revisions or second reservation for a dispatch refuse;
durable quarantine for such admission conflicts is not implemented. Real source verifier,
terminal-release resolution, customer quotas and joined admission/dispatch activation remain
gated. Provider calls are never executed by this repository.

Final current qualification:156PASS38.86s, zero skipped/errors/failures:115unit/SQLite cases
plus41canonical PostgreSQL cases, including10new schema and15new SQL-repository cases. Actual
PG covers positive immutable transition chains, duplicate operation replay, concurrent cap
wait/refusal, claim/unknown/cancel behavior, accepted expense/correction/credit/platform
reconciliation, backlog/rollback and missing-event commit refusal. Schema-only predecessor
run127PASS and later149/152 runs are separate overlapping evidence, not additive. Actual
barriers additionally prove expense-account SHARE versus admission UPDATE wait and fresh
expense inclusion, claim-winner versus cancellation wait/no-refund, and business-savepoint
rollback removing hold/events while retaining the parent guard. Four strict revision cases
refuse booleans and out-of-range values at the SQL repository entry. No actual provider truth,
actor authorization, full old/new writer closure,
production financial role, legacy admission cutover, sustained load or full-make-check
acceptance is claimed. Evidence hashes pin the inspected pre-commit candidate.

Evidence: `/home/Fool/bam-hosting-lab/database-architecture-20261204-9adc59/local-work/financial-reservation-schema-pg-evidence/attempt04`.
The single cached PG16.15 fixture had384MiB equal memory/swap limits,1CPU, network disabled
and3072MiB three-sample pressure guard; minimum sampled availability5814.7734375MiB, no
low samples. Owned container/volume absence, socket removal and child completion were
verified before releasing the slot. Full source/role reviews and integration requalification
remain required; no publication, live DDL, credentials, restore or purge was performed.

Known integration gate: this branch's policy-catalogue tests currently show2FAIL20PASS,
because the2inbox and3financial authority entries are not in its older catalogue. The inbox
entries already exist in Claude's reviewed78c83248; the three financial additions must be
SECURITY_AUTHORITY, with tenant=None on budgets/events and the actual tenant_id locator on
reservations, no generic exposure or barrier target. Narrow owner review was requested
before touching that shared file. This focused qualification is not a full-green integrated
suite and does not authorize publication. No unknown table is implicitly exposed meanwhile.
