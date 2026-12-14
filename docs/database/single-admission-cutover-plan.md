# Single LLM admission cutover: review before worker changes

Status: proposed implementation sequence, LOCAL ONLY, no activation. Integration source:
Claude51dab2b1; financial sourcea9f6eb1a and deny-first mappinga7ad5529. Revision0094 is
present;0095 is unclaimed and must be allocated before any successor migration. This plan
does not reopen the accepted co-located PostgreSQL/one-root authority architecture.

## Current source inventory and disposition

| Existing source | Observed source behavior | Cutover disposition |
|---|---|---|
| workers/llm/client.py:run | Temporal-result and derivative-cache hits precede spend reservation; otherwise Budget.reserve once around a whole structured run, then check_tokens; retries/reasks may emit several requests | Preserve cache/result semantics under existing source/private authority; replace the monetary/token admission block as ONE selected path, not another hold beside it |
| workers/llm/client.py:finally | release_reservation deletes the hold, even on failure; cleanup exceptions suppressed | FINANCIAL path must never call legacy release; claimed/uncertain exposure remains. Legacy behavior stays until its invocations drain |
| workers/llm/store.py:SqlCallStore.reserve | Opens a separate Session/root and commits; delegates tenant/project/build USD caps | Retain only LEGACY backend. FINANCIAL adapter receives the existing joined Session/root and cannot use this method |
| api/llm/repository.py:LlmBudgetReservationRepository | Tenant advisory lock; sums unexpired estimated USD rows and llm_calls spend; release deletes | Useful existing serialization, not authoritative actual expense or durable financial history. Superseded for NEW FINANCIAL dispatches only; no dual writes/backfill by assumption |
| api/token_budget/models.py + repository.py | project_token_caps and effective BudgetCaps; absent row uses existing contract defaults | Retain as token-policy source, including raise-once/If-Match/audit semantics; snapshot current row revision or explicit default-contract version inside guarded admission |
| workers/llm/budget.py | Recorded USD/token checks, alias pricing fallback, per-process blind-alias refusal and alerts | Preserve limits/policy meanings. New path atomically checks accepted usage plus outstanding reservations; existing estimated USD basis is explicitly legacy, not converted into provider expense |
| workers/llm/meter.py | Cognee/LiteLLM finished-call callbacks; step checks and cancellation flags; not a universal per-request pre-dispatch reservation | Must gain a real fail-closed pre-dispatch adapter or remain outside FINANCIAL activation. A logging callback cannot enforce admission |
| workers/llm/embed.py | Bifrost embedding requests checked/metered under a scoped context; cache hits avoid a request | Every noncached batch needs the same dispatcher/admission boundary; preserve per-batch identity and unknown usage |
| financial_reservations0094 | Private account/currency exposure, dispatch-bound hold, retained events, bounded ledger reconciliation; no runtime grants | Global financial leg of ONE admission, not sufficient tenant/run quota or actor authorization by itself |
| expense ledger0089 + consumer inbox0093 | Verified actual expense/corrections; distinct original measurements, economic postings and delivery receipts | Preserve identities/quarantine/append-only signed deltas; use retained posting adapter. Never treat llm_calls estimates or a callback boolean as verified actual expense |

Observed code posts max_tokens to Bifrost, but a source field is not proof of every model's
billable token/reasoning/retry/route bound. The current missing-token/usage parsing can become
zero; FINANCIAL ingestion must preserve UNKNOWN rather than use those defaults as settlement.
No model/provider capability, pricing completeness or sustained capacity is inferred here.

## One backend and one admission unit

The unit is ONE outbound provider-request attempt, with a retained logical invocation parent.
Structured reasks and transport retries are distinct attempts when they may cause another
billable effect. They do not also inherit a second monetary hold for the entire invocation.
A logical run can contain multiple such attempts, but each has one globally unique retained
dispatch ID and exactly one admission backend. Cache-result reuse makes no provider attempt
and no actual expense; any customer consumption accounting is separate and not enabled here.

Before dispatch, persist an immutable logical invocation reference and an attempt reference
with tenant/project, retained logical command/run, activity/work identity, request payload
digest, prompt/schema/model-routing versions, ordinal and original attribution. Temporal's
activity attempt number, random owner UUID and derivative cache key alone are insufficient:
restoring/retrying a crashed task must recover its prior attempt, not mint another liability.
temporal_runs is an execution projection, not a new logical-command authority.

Choose LEGACY or FINANCIAL from a retained backend binding at invocation enrollment; bind it
to the account rollout generation. Existing invocations retain their original backend. A
worker environment flag may request enrollment mode but cannot rewrite the retained choice.
Missing/ambiguous/stale binding refuses dispatch. FINANCIAL failure NEVER falls back to
LEGACY, even if legacy has no configured USD cap. A shadow comparison is non-reserving:
no reserve/reconcile mutation, no claim, no RPC and no hypothetical result called ALLOW.

Account rollout is all-or-none across producers using that financial account. Do not enable
strict account admission for only the wrapper while Cognee, embeddings, Bifrost failover or
another legacy producer can spend from the same account unobserved. Before activation either
all such dispatchers use the reviewed gateway, or the pilot uses an independently enrolled
account with complete supported producer coverage. No new real account/credential is being
created or borrowed by this plan.

## Exact local transaction and SQL trust boundary

Preparation may capture immutable request/price/source identities in a separate bounded
transaction; it is not permission to invoke a model. External provider/source verification
and an independently issued recovery permit occur OUTSIDE guarded SQL. No RPC under locks.

The admission command then adopts ONE verified fixed-login Session/root:

1. Typed C0 credential/issuer-component receipt. Human commands hold current R0 issuer/
   principal/exact identity/family. Job commands require a separately reviewed job entry
   with explicit current global service/job-stop guards at R0; absent human family never
   permits skipping global eligibility. The exact job guard/schema belongs to69a986 and
   is not yet implemented or silently defined by this plan.
2. R1 FinancialAccount UPDATE then financial budget UPDATE. Reconcile all accepted unapplied
   expense postings within the bounded limit or refuse backlog; never admit against a page.
3. R2 Tenant UPDATE for tenant-wide quota admission; R3 Project UPDATE for project/token/run
   quota admission. Canonical ordering for any multi-parent command, no SHARE upgrades.
4. R4 actor/grant/epoch and R5 applicable admission/lease/one-use guards. Refresh eligibility
   after waits and check deadlines after financial waits and final flush. A recovery permit,
   cached grant projection or historical ALLOW is not current authority.
5. Guard exact dispatch/policy/source at R6, operation/fence at R7, then write R8 scope and
   financial reservations and R9 audit/outbox atomically. Required earlier parents stay
   outside the business savepoint; a late denial rolls business back while retaining required
   security-only denial. Every implicit FK/trigger lock must fit the reviewed graph.

The current `prepare_customer_session`/admit factory acquires R2–R4 immediately after R0.
Do not call it and then acquire finance R1: that composition inverts the selected order.
Financial admission needs explicit phased R0 -> R1 -> R2–R5 ports on one connection/root;
nested finance under an already prepared customer port is not an equivalent shortcut.

Existing token-cap create/raise/update writers must take compatible Project/tenant guards;
their current row-version/audit checks alone do not serialize with this new admission.
Prospective token and monetary holds need durable tenant/project/run projections/events;
0094 does not supply those. Each reservation records its exact policy version, measurement
basis and price bound. Current BudgetCaps thresholds/defaults remain unchanged unless the
owner separately approves a policy change. Do not silently replace a legacy estimated USD
counter with actual provider expense or use one to pretend the other is reconciled.

Generic READ/JOB/COMMAND/PRIVATE credentials get NO raw financial table DML. The selected
outer authenticated command/job SQL boundary must validate the unforgeable caller/operation
and current grant, then execute private financial functions inside that same transaction.
The limited NOLOGIN finance function owner can receive narrowly required finance/source
privileges; only the independently reviewed outer owner may EXECUTE its private inner entry.
No direct LOGIN EXECUTE grant to an actor-UUID-taking financial function. A separate finance
ingestion component uses its own enrolled account/source adapter and pool for provider facts;
do not call it synchronously under a tenant transaction or claim a distributed atomic commit.

Auth owner69a986 owns the outer current-human/job-authority boundary. Long Temporal execution
requires an explicit current job grant and revocation policy; origin user attribution is not
a reusable human session. An ordinary worker must not receive COMMAND credentials merely to
bridge missing authorization. Exact job/actor/SQL owner and default-ACL matrix is a gate;
this DB plan does not invent a parallel auth/session implementation or widen a purpose.
Existing `bam_auth.assert_credential_v1` and `lock_identity_v1` require COMMAND and human
issuer/family lineage. JOB must not call them with a fake origin user/family or receive
COMMAND credentials to make them pass. A future typed job entry must bind current retained
grant/run/source revisions and original dispatch claim/fence, not just a dictionary or
an origin-user attribution. Hard-quota snapshots and claim operations bind those exact
revisions; capture metadata remains separate from the guarded current-authority check.

## Claim, retry, publication and settlement

Commit the admission/intent before an independent dispatcher rechecks current rollout,
job/tenant/project eligibility and original attempt under the same reviewed guards. Claim
the HELD attempt before RPC. A loser/replay cannot send. Provider idempotency support must
be verified per adapter: missing ACK is UNKNOWN, not permission to repeat under a new ID.
An intentionally new retry requires a new bounded admission while prior uncertainty stays
held; correlate them under the original logical invocation. Do not deduplicate unrelated
requests by equal token counts or equal content hash.

Derivative coalescing leases coordinate cache work, not economic identity. The current
timeout path that asks the model without a cache hold cannot bypass a mandatory durable
dispatch claim. Cache/source/private-owner authorization remains required even when a cache
hit spends no money. Do not publish a derivative merely because a reservation exists.

After the response, append raw usage with provider/account/source generation and original
attempt identity, token categories, model/route, retries/latency, pricing version and quality.
Absent/partial cost/tokens stay UNKNOWN/INCOMPLETE. Wrapper, callback and provider/invoice
observations correlate to the same attempt/source facts; no duplicate expense. Completion
publication needs fresh guarded source/session/job eligibility and audit/outbox, separate
from already incurred external expenditure.

Known usage may update consumption projections, but it does not automatically close global
financial exposure. 0094 intentionally has no post-claim terminal refund API. Before normal
FINANCIAL traffic, implement a real terminal-resolution verifier binding dispatch, all retry
and provider effects, exact reservation revision/generation and immutable evidence. An actual
partial invoice or timeout is insufficient. Record verified zero explicitly; do not run the
legacy finally-delete path. Actual expense can exceed its estimate/cap and still must be
recorded. Customer usage and customer charge remain distinct, disabled economic authorities.

## Cutover, rollback and crash recovery

Quiesce new invocations for the account; drain or explicitly reconcile every prior LEGACY
attempt, including expired/deleted holds whose external disposition is unknown. Preserve
legacy llm_calls and old holds; do not fabricate settled history or purge. Retain independent
provider/economic reconciliation evidence and approved baseline; unresolved old exposure
blocks strict activation rather than becoming zero. Fencing rejects stale workers/claims
and old backend generations, including still-open SQL connections. Then allow new retained
FINANCIAL enrollments. A READY probe or environment toggle cannot perform this cutover.

Rollback before dispatch can cancel serialized HELD intents. Once claimed, preserve holds,
inboxes, economic facts and uncertain effects. Stop new FINANCIAL enrollments and reconcile;
do not switch the same invocation to LEGACY or resume unrestricted spend while liability is
unresolved. Restore must reconcile external recovery/revocation/deletion high-water and all
attempt/backend generations in an outbound-disabled copy. Old worker/Temporal/SMTP copies
must be fenced and drained; SQL snapshot epochs alone roll back and cannot supply that proof.

## Issue-sized implementation sequence and acceptance

| Slice | Proposed files/owner boundary | Required evidence |
|---|---|---|
| A. Durable invocation/backend/attempt + scoped quota contract | DB NEWadmission package/models/migration/tests; reuse BudgetCaps and existing price/usage identities; allocate successor head first | Exact scoped PK/FK/uniqueness, zero fabricated backfill, one backend per invocation, immutable request identity, no invocation/attempt double hold |
| B. Finance source/verifier and terminal-resolution ports | DB private source/evidence/finance SQL; operator enrollment, no default role | Restricted-role negatives, provider/account binding, actual/correction/credit/zero/unknown and full retry coverage; no real credentials in tests |
| C. Joined human/job admission SQL | Auth69 outer boundary; DB inner financial/quota commands, D1/D3 review | Same root C0–R9; cap-policy-writer barriers, late denial/flush/UNKNOWN commit, no generic financial DML; typed job revocation semantics |
| D. Worker adapter contract | NEWworker admission adapter/tests first, no client wiring until review | Deterministic persisted replay, exclusive backend, claim-to-send winner; no fallback/new producer IDs; fake gateway asserts zero network on every denial |
| E. Cohesive caller cutover | Reviewed minimal changes to workers/llm/{client,store,budget,meter,embed}.py and token-budget policy writers only | LlmClient cache/fresh/reask/retry/stream failures, Cognee and embedding pre-dispatch enforcement, all direct Bifrost producers covered; one reserve/claim and no legacy finally-release in FINANCIAL mode |
| F. Account drain/rollback/recovery and integration | Hosting recovery interfaces + DB register/evidence; no activation here | Crash before/after admit/claim/send/ACK/settle, stale workers, lost callback and restored inbox; actual provider test capability, isolated restore, sustained load and explicit activation approval |

No worker files are reserved by this document; request exact path agreement before E.
Hot schema/contract/state-machine changes need their owners' review. Planned repository and
server acceptance must include explicit deny cases for missing model price/bound, private
source scope, grant revocation during waits, concurrent quota changes and budget pressure.
Synthetic 0094 cap tests and public HTTP200 are not end-to-end admission acceptance.
