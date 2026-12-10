# Slice A model plan: durable single-admission foundation

LOCAL contract-first plan under FIN-2, based on integrationfb9ac861 and accepted6cab486b.
Private revision0095_llm_admission_foundation ->0094_financial_reservations was allocated
by integration owner49eb21 (40311). The committed plan is d51cfc29, with auth composition
clarification59c42608. No worker caller or auth path changes.
This plan reserves NEW`llm_admission/` modules, focused tests and one migration/runbook only.
Do not install grants, enroll real accounts, adopt old invocations or turn admission on.

## Exact seven proposed relations

| Relation | Ownership and immutable identity | Required content/invariants |
|---|---|---|
| account_admission_modes | Global financial authority; PK/FK financial_accounts.id RESTRICT | LEGACY/QUIESCED/FINANCIAL; generation>=1; exact rollout/evidence fingerprint; last audit UUID RESTRICT FK; update increments generation and requires a new retained audit. No default mode row or secret. Historical choice is also retained in every invocation |
| admission_policy_snapshots | Tenant/project authority; UUID PK, UNIQUE(tenant,project,id), exact Project composite FK and Tenant RESTRICT FK | Existing BudgetCaps document, cap source row UUID+row_version or explicit default-contract identity, separate versioned legacy-estimate monetary profile, canonical snapshot hash, observed/created time; immutable. No FK to a mutable policy row_version; historical snapshots must not block cap changes |
| admission_invocations | Tenant/project authority; UUID PK and scoped key; UNIQUE(tenant,project,logical_command_key,call_slot) | Immutable original request/prompt/schema/routing hashes, account FK, backend+rollout generation, work/source reference and origin attribution; optional exact scoped temporal_runs FK as execution evidence only, not job authorization. Caller operation/call_slot must be recoverable, never regenerated on a crash |
| admission_attempts | Tenant/project authority; scoped UUID PK/FK invocation; UNIQUE(invocation_id,ordinal) | One outbound request attempt; exact request digest and policy_snapshot FK, backend/rollout binding equal to invocation. FINANCIAL requires original dispatch_price_bindings ID equal to attempt UUID; LEGACY has no new financial binding. Retry/reask uses a new explicitly authorized ordinal; lost ACK reuses the original attempt |
| admission_attempt_events | Same tenant/project authority; UUID PK; exact scoped attempt FK; UNIQUE(attempt_id,sequence), UNIQUE(attempt_id,operation_id) | Append-only lifecycle transitions for prepare/admit/claim/observe/refuse/uncertain/cancel, exact prior/next state and revision, evidence reference/quality and time; attempt projection must match its latest event at commit. Lifecycle cannot be inferred from several quota dimensions or from a legacy cost row |
| scoped_quota_reservations | Tenant/project authority of the attempt; scoped UUID PK/FK attempt; UNIQUE(attempt_id,scope_kind) | TOKEN_WORKFLOW/TOKEN_SUB_SKILL/TOKEN_KNOWLEDGE or LEGACY_ESTIMATED_USD_TENANT/PROJECT/BUILD; canonical scope key; unit TOKEN/USD; exact held bound, policy_snapshot, current state/revision/claim and timestamps. Tenant USD scope key excludes originating project, while project_id still identifies the row's owning attempt |
| scoped_quota_events | Same tenant/project ownership; UUID PK, scoped reservation FK | Append-only sequence, operation UUID and original usage observation FK where applicable, exact before/after held and consumed deltas, unit/quality, policy fingerprint and time. UNIQUE(reservation,sequence), UNIQUE(reservation,operation), unique applicable measurement identity. Unknown quantities never silently become zero or release holds |

Every tenant/project relation has exact composite parent closure and stable named keys.
Origin actor/user IDs are provenance only; no new authentication policy types. No private
prompt/document bodies enter these tables. Request/source digests are not download grants.
Only the policy snapshot has JSON, decoded through existing `BudgetCaps` and a bounded
internal monetary profile; add that column explicitly as an opaque non-object carrier to
the source catalogue. All seven relations are SECURITY_AUTHORITY with zero generic exposure.
The modes table has no tenant locator; all other rows declare their actual tenant/project
locators. Their presence in a pure barrier candidate list does not install any policy.

Nullable execution-reference FKs use MATCH SIMPLE for absent evidence. The referenced
Temporal execution is not a logical command and may change across recovery; preserve the
original logical command/call_slot/backend identity. Reject attempts to bind another
tenant/project execution, snapshot, invocation, reservation or usage source. No orphan repair.

## Policy version and quota semantics

The cap snapshot copies `project_token_caps` under the SAME R2 Tenant/R3 Project guards
that slice E adds to create/raise/update. A stored row requires exact row UUID/version>=1.
Source row UUID/version are immutable captured DATA, with no FK to project_token_caps,
including no FK to its row ID; all cap VALUES are copied and verified under current guards.
An absent row requires source_version0 plus the existing BudgetCaps schema/default identity;
it is not a missing-policy fallback. Re-read after waits. Use existing BudgetCaps defaults,
scope enums, thresholds and validation without duplicating a wire model or changing limits.

Long invocations do not pin a weaker old policy forever: each newly admitted provider
attempt captures current caps and any stricter applicable invocation policy. Existing held
liability keeps its original source/version; lowering a cap may block further attempts but
cannot erase that liability. The financial account guard in0094 remains mandatory for the
FINANCIAL backend even when a legacy monetary limit is explicitly absent.

Token policy and monetary policy are distinct. USD tenant/project/build values retain the
existing `llm_calls`-estimate accounting basis, explicitly labelled; actual provider expense
belongs to0094/expense ledger. Customer billing remains separate. A missing price/upper
bound cannot be substituted by last derivative cost for strict admission. B supplies an
authenticated complete bound or refuses. A historical source cap ID/version is evidence,
not permission to mutate the live cap or bypass current policy.

Scope totals can initially be derived from retained events and outstanding reservations
under Tenant UPDATE/Project UPDATE guards, with bounded indexed queries; no second mutable
quota-wallet table is needed before measurement. Index tenant/scope_kind/scope_key/state
for holds and tenant/scope_kind/scope_key/recorded_at/id for events. Never sum across scope
dimensions for usage/billing: one request can constrain workflow and sub-skill limits at
once while remaining ONE physical request/expense. Oversized/incomplete reconciliation
refuses admission rather than inspecting the first page. No capacity claim is implied.

Legacy counters need a retained, completeness-labelled cutover baseline and original source
receipts. Do not append llm_calls and normalized observations for the same attempt as two
consumptions. Do not infer a complete zero from legacy missing-token defaults. The baseline
is a reviewed import, not a fabricated backfill or automatic history rewrite.

## Transitions, rank and caller boundary

Modes start explicitly enrolled, not auto-enabled from environment. Changing account mode
or generation requires separately reviewed operator authority/audit and the accepted drain
protocol. An invocation's backend/account/generation cannot change in place; stale workers
must fail the current rollout/claim guard. A mode row alone is not independent recovery
fencing. Tenant callers cannot choose another financial account from a request parameter.

Prepare immutable invocation/attempt/dispatch/policy identities in a bounded idempotent
preparation phase where needed for FK order; preparation never authorizes an RPC. Actual
admission retains C0/R0 then R1 financial account/budget UPDATE, R2 Tenant UPDATE, R3 Project
UPDATE, R4/R5 current grants/session/job, R6 exact prepared sources, R7 command/claim and
R8/R9 reservations/events/audit/outbox. No lock upgrade or earlier parent reacquisition.
The same-root late-denial/savepoint semantics remain mandatory. Owner-only SQL inner ports
are called by the reviewed outer human/job authority boundary, not raw generic LOGIN DML.

Composition prerequisite from auth owner review40307: the existing customer preparation
factory proceeds R0 -> R2–R4, so finance cannot be nested afterward. Admission needs explicit
phased R0 -> R1 -> R2–R5 on the original root. Existing C0/R0 human SQL requires COMMAND;
workers cannot use it with fake origin users/families or broaden JOB into COMMAND. The
separate typed job boundary must freeze its exact global-stop/service guard at R0, before
finance, plus current retained grant/run/source revisions and original dispatch fence.
Those identifiers/captures belong in attempt/quota fingerprints and events, but are not
authority by themselves. The job guard implementation belongs to69a986 and remains absent;
no worker or admission route may be enabled awaiting it. Recheck clock/credential/recovery
permit after R1 waits and final flush. A domain late denial may roll back new uncommitted
HELD intent; it must never refund an already claimed or UNKNOWN external financial effect.

The account mode row is R1, ordered FinancialAccount -> account_admission_modes -> financial
budget before R2 Tenant. Mode changes take the account mode FOR NO KEY UPDATE upfront and
hold it through commit; admission uses its declared compatible strongest mode before lower
ranks. No SHARE upgrade below tenant/project guards. Captured invocation generations do
not FK to the mutable current generation. All seven tables refuse nonempty downgrade with
no CASCADE; no trigger or mutation is added to legacy llm_budget_reservations.

Attempt/hold projection changes require matching append-only evidence at commit. HELD may
be cancelled before a claim wins; CLAIMED/UNCERTAIN cannot be freed by expiry, cleanup or
rollback to an older backend choice. OBSERVED output is distinct from financially SETTLED;
only slice B's exact verified terminal-resolution interface may release post-claim holds.
No new consumer, provider or terminal verifier is enabled by the schema alone.

## Implementation and acceptance order

First implement the cap-snapshot parser/hash contract with existing BudgetCaps, using
synthetic frozen sources only. Then freeze the seven-table ORM/DDL with named constraints,
immutable/event guards and owner-only default ACL checks. Qualify the single head, exact
metadata check, empty roundtrip, nonempty downgrade refusal, collision/busy refusal and
scope negatives. Downgrade uses no CASCADE and cannot discard backend/attempt/hold history.

Repository/port acceptance must prove exact logical replay despite Temporal retry/restore,
changed-content conflicts, same-account rollout fencing, attempt ordinal uniqueness, current
cap version after wait, Project/Tenant policy-writer serialization, quota dimension isolation,
unknown measurement handling and duplicate source reconciliation. Recovery preserves original
IDs and external generation/high-water fencing. Actual worker dispatch remains slice E,
only after A–D review; no worker file is changed or reserved by this schema plan.

The initial six-relation sketch was amended before DDL: a physical attempt needs its own
append-only lifecycle even when several quota dimensions exist or its backend is LEGACY.
Adding admission_attempt_events avoids incorrectly treating quota events as the single
attempt history; it adds no new engine, route or accounting domain.

Current contract implementation: `llm_admission.policy_snapshot` uses internal frozen values
and the existing BudgetCaps wire model, no duplicate Pydantic contract. Strict retained
decoding binds scope, cap row UUID/version or explicit default definition, monetary basis,
boundary convention and canonical profile hash. Capture timestamps are stored separately
from policy identity. Unknown definition hashes require a reviewed decoder/migration; a
new deployment cannot silently reinterpret historical snapshots. This metadata cannot attest
live cap reads or grants. No0095 DDL, model discovery, worker adapter, role or admission is
enabled by this first contract milestone.

## Slice-A schema implementation boundary

The local0095 implementation adds the seven discovered models, named exact scope keys,
owner-only frozen table DDL and invoker integrity triggers. A prerequisite unique key on
`temporal_runs(tenant_id,project_id,id)` anchors the optional execution reference; the
existing Temporal identity/state/service behaviour is unchanged. Dropping that key uses
no CASCADE, so a later dependent consumer must be explicitly migrated first. Busy parent
locks, existing target names and unexpected default privileges refuse the upgrade in its
transaction. The existing0094 migration test now checks drift at the current head before
returning to its own revision; its original retention and refusal assertions remain.

Deferred checks require the latest attempt/quota event to match its current projection at
commit. The guards retain claims and immutable preparation/admission/claim/observation
anchors, refuse nonfinite quantities/clocks, and retain held exposure when usage is unknown.
Mode generation may advance without modifying historical invocations; stale invocations
cannot admit/claim a new outbound attempt under the retired generation. These are data
integrity checks, not proof of current actor authority, complete quota accounting or a
trusted provider terminal result. Owner privileges remain powerful by design and require
separate operational containment; no generic runtime role receives these tables/functions.

All seven catalogue entries deny generic exposure. The six tenant/project locators extend
the *pure* barrier candidate inventory; this slice installs no RLS policy. The policy JSON
is an explicitly opaque semantic carrier, and logical/scope keys are non-object identifiers.
Neither classification grants private data access or makes a digest an authenticated proof.

Remaining before worker cutover: slice B verifier/bound/terminal-resolution ports; slice C
phased human/job trusted SQL entry and current authority; slice D adapter/replay semantics;
slice E producer coverage, current-policy writer locks, drain/baseline reconciliation and
single-backend caller replacement. No legacy trigger, real account enrollment, callback,
worker admission, credential grant or provider call is enabled by this schema milestone.

Focused qualification: 120 PASS (90 unit/metadata +30 actual owned PostgreSQL cases), zero
skips/errors/failures. This includes20 new admission PG cases and10 existing0094 migration
cases composed with the successor head; counts are not added to earlier overlapping runs.
The exact frozen source/evidence is retained in the DBA artifact directory under
`local-work/admission-foundation-pg-evidence/attempt05` with `FINAL.json` beside attempts.
The container and owned volume were removed. Ruff, Black check and strict mypy on the nine
changed code/test modules pass. Full `make check`, actual restricted admission roles, real
provider verification, job authority and hosted performance/recovery tests are NOT RUN.
The initial metadata negative exposed the missing Temporal composite anchor; it was fixed
before the first PG migration run. This local foundation is ready for scoped source review,
not activation or a statement that the complete database replacement is finished.
