# FIN-2 B: finance verification and terminal-resolution ports

LOCAL and DISABLED. `llm_admission.finance_ports` contains deterministic validators and
planning code. It installs no role, SQL routine, enrollment, provider client or migration.
Its `FinanceVerifier` protocol has no default implementation. Certificates must come from
a trusted operator-enrolled implementation that authenticates the original source and
keeps evidence in approved custody. A hash, Python constructor, caller boolean, callback
usage total or customer-selected adapter is not that implementation.

## Bound before admission

`DispatchRequest` binds the original logical invocation, dispatch UUID, immutable request,
account, historical price/model selection, attribution and mode generation. A bound verifier
must authenticate COMPLETE route/model/fee/token/reasoning/retry/fanout limits for that exact
request. If any billable category or provider enforcement is uncertain it returns None;
zero is never a fallback. Each price rule needs an explicit same-unit ceiling. The calculator
conservatively prices inclusive/subset categories independently, adds the explicit maximum
fee per request, includes the authenticated maximum billable-request multiplicity, then
rounds the whole sum UP to 12 decimal places with exact rational arithmetic. It does not
reuse the estimate's subset subtraction or half-even rounding, which can understate a bound.
Unrepresentable totals refuse before a hold. Conservative overreservation is intentional.

The operator enrollment binds account, authority ID, generation, nonsecret key version,
capability and validity interval. Receipt lifetime is at most60seconds. Verify source I/O
outside SQL locks. Under the joined trusted command, reread current enrollment, original
request/price and generations, then revalidate receipt clock after R1 blocking waits and
final flush. This code cannot attest that its enrollment argument was read from SQL.
Only the actual trusted boundary may supply it; neither generic tenant nor worker caller
can select an authority or mint a receipt. A quote is not an actor/job authorization.

## Terminal closure, actual expenses and unknown liability

`TerminalRequest` binds the original reservation, claim UUID, exact reservation revision,
backend generation, request, price, account/currency, exact immutable attribution and
complete retained reconciliation evidence. Effects use the existing `ExpenseStatement`
and retained posting UUID, not a second economic identity. Use ONE latest accepted target
per `(account, source_generation, economic_key)` after all corrections/credits, never add
the original and corrected target as separate expenses. Observation/transport UUIDs cannot
mint another expense. The future SQL reader must verify posting receipts, latest sequences,
all related retries/effects and complete backlog under financial account serialization;
a request containing a tuple is not proof that the tuple is complete.

A terminal adapter must authenticate final provider closure of every possible effect,
including retries and lost acknowledgements, and bind its receipt to that exact request.
FINALIZED requires the exact nonzero retained actual total; VERIFIED_ZERO is an explicit
separate final assertion, including when there are no economic postings. UNKNOWN/PARTIAL
have no final numeric total and produce no release plan. Credits and actual expenses above
the cap remain recorded; the plan never reprices, clips or subtracts an actual expense.

`plan_resolution` requires a current fully reconciled budget, exact budget/hold revisions,
current eligible enrollment, fresh bound receipt and covered outstanding hold. It returns
an immutable *plan* reducing only that original hold and preserving net actual expense.
It does not change the existing `Reservation` state, commit, release SQL funds, authorize
an RPC, or confer a reusable capability. The original0094 intentionally refuses all post-claim terminal transitions; the local0096
candidate adds a private guarded transition but is NOT PG-qualified or enabled. Persisting a plan requires the reviewed successor schema,
one-time receipt/operation arbitration, same-root current rereads/CAS, append-only event,
audit/outbox and financial role boundary; never act on a detached plan later.

## Remaining implementation and acceptance

No real provider verifier, custody implementation, operator enrollment SQL, financial role
or terminal settlement routine is present here. These remain prerequisites to FINANCIAL
traffic, alongside the phased C0/R0->R1->R2+ human/job boundary. The pure ports consumed no revision; the following local schema candidate uses the
reserved0096 successor. A successor migration must preserve all0094 evidence, add durable terminal
receipts and explicit resolved-state transitions, refuse nonempty/unsafe rollback, and
prove actual restricted-role and crash/replay tests before installation. A provider can
still report later corrections: retain them and account overrun even after a correctly
verified release; never resurrect a dispatch or silently reopen spending under a new ID.

Tests use synthetic certificates/enrollments only. They prove exact arithmetic, binding,
unknown/partial refusal, zero/correction/credit semantics, revision/freshness/role-capability
mismatches and immutable planning. They are not financial/legal/provider acceptance.

Focused evidence:97PASS (new port cases plus existing pure exposure/expense-ledger cases),
strict mypy, Ruff and Black checks pass on the two new code/test files. Logs, exact source
hashes and XML are retained under `local-work/admission-finance-ports-evidence` in the DBA
artifact directory. No PG or full-suite run is claimed for these pure ports.

Whole-invocation release gate (owner review amendment): `TerminalRequest` now requires an
`InvocationReconciliation` containing every retained attempt, including failed/unknown
siblings. All rows have exact IDs/ordinals/revisions, request/hold/claim captures and typed
closure evidence. Missing/duplicate/gapped/overflow inventory refuses. UNKNOWN/INCOMPLETE
anywhere blocks a release plan even when the target has a fresh final certificate. The
inventory is bound into the verifier request fingerprint, so changed siblings require a
new verification. The SQL reader must independently prove the complete current census
under the shared financial-account guard; these internal values do not prove that read.
This amendment does not authorize0096 or enable the old settlement API. Focused combined
follow-up:145PASS, including unknown siblings, retained unsent evidence, changed inventory
and missing/cross-invocation/claim mismatch negatives; existing B/D tests remain included.
