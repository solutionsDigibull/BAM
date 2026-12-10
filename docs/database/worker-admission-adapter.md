# FIN-2 D: single-attempt worker admission adapter

LOCAL/DISABLED. `sbam_workers.llm.admission_adapter` is a concrete asynchronous coordinator
against a typed `AdmissionGateway` port. It has no default gateway, no SQL connection,
provider SDK, credential, HTTP client or existing LLM caller wiring. The injected transport
must be the existing reviewed Bifrost path; this module creates no direct-provider bypass.
All protocol records are internal Python values, not new Pydantic/API contracts or proof
that the future gateway is trusted. A worker cannot choose its own gateway in production.

## Dispatch and recovery

One adapter instance is single-use, with its local consumed flag set before the first await.
The original retained `DispatchRequest` binds invocation, physical dispatch ID, request,
account/price/attribution and mode generation. The gateway must reread and arbitrate those
identities durably. Preparation can return a currently authorized retained result; that
replay performs no admission, claim or provider RPC. A LEGACY backend or changed generation
refuses here. Slice E selects the retained legacy implementation separately; errors in this
FINANCIAL coordinator never switch backend or produce a new attempt identity.

The coordinator calls admit, requires a COMMITTED receipt, then calls claim. Only a fresh
WON claim acknowledged after its transaction commits permits a send. REPLAY of a previous
claim is not another send permission, even when no one can prove that its original worker
reached the network. UNKNOWN commit/acknowledgement, missing/changed content, refusal,
future/expired receipt or regressed clock causes no send. The exact original dispatch UUID
is passed to Bifrost as its correlation/idempotency identity; provider idempotency support
must be independently verified, never assumed. The adapter performs no automatic retry.
A transport retry that may bill again needs a separately retained/admitted attempt.

The gateway must implement a current typed human/job boundary, complete finance bound and
same-root C0/R0->R1->R2+ authority/quota/hold/claim/audit/outbox before returning receipts.
A receipt constructor or tenant COMMAND credential is insufficient. The complete gateway
implementation remains absent; in-memory tests demonstrate the port's required behavior,
not actual PostgreSQL all-writer, financial ACL or current-authority enforcement.

## Publication and failure

The transport returns a typed completion with original physical usage evidence or explicit
None for unknown usage. No cost/token zero is manufactured. A mismatched tenant/project/
actor/run/attempt observation is refused and retained as uncertain after the possible
provider effect. Original producer/account/generation identity verification remains with
the trusted metering path. Reply bodies and canonical hashes must be independently checked
by the gateway; the worker-provided hash alone is not custody or source verification.

Publishing a response is a separate fresh guarded command. Provider completion, a prior
admission or the old claim is not current source/private/session/job authorization. The
gateway must retain true usage/economic evidence even when business publication is denied.
Only a matching COMMITTED publication receipt exposes the result to the calling pipeline.
Late denial or UNKNOWN returns no result; incurred expenditure and claimed holds remain.

Provider/evidence/clock failures or lost publication acknowledgements attempt a fixed,
idempotent uncertainty update, never refund/cancel. Structured `uncertainty_recorded`
distinguishes its acknowledgement from the underlying provider failure. Ordinary gateway/
provider failure details are redacted from the outward exception and its implicit context.
Cancellation/interrupt preserves the initiating BaseException with a fixed retention note.
No `finally` deletion or legacy release path exists. Recovery rereads the original identities;
a new adapter instance cannot turn an old committed claim into a fresh winner.

## Acceptance boundary

Tests simulate a trusted durable gateway, including a serialized claim winner and connected
complete-bound validation. They cover replay, all denial/UNKNOWN stages, stale content,
backend/generation changes, expiry/regression, provider/cancellation/uncertainty failures,
late publication denial/lost ACK, original observation attribution and no duplicate send.
They do not prove production SQL, network partitions across hosts, real provider retry
semantics, actual SDK/Bifrost integration or worker-image deployment. Those remain C/E/F
acceptance with no runtime activation authorized by this new module.

Focused result:132PASS (35 new adapter cases,49 finance-port cases and48 existing exposure/
ledger cases), no skips/errors/failures. Ruff, Black and strict mypy pass on both new code/
test files; full `make check` and runtime suites NOT RUN. Exact logs/XML/source hashes are
retained under `local-work/worker-admission-adapter-evidence` in the DBA artifact directory.
No running container or resource slot was used by this milestone.

Claim interface hardening: a fresh WON receipt must explicitly name the SAME reservation
UUID as the committed admission, in addition to original request/claim/expiry binding.
Missing or changed reservation identity refuses before transport. This adds no caller
permission; it makes accidental/malformed cross-hold gateway receipts unusable.
Focused combined follow-up:135PASS (36 adapter +51 finance-port +48 existing pure cases),
strict type/lint/format checks pass. Earlier132/134 results remain pinned to their sources.
