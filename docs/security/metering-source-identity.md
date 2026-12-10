# Physical observation identity: local implementation boundary

This internal component starts the metering foundation. It does not replace existing llm_calls,
derivative/inflight keys, budget reservations, knowledge counters or the LlmUsage API models.
No migration, model discovery, route, worker adapter, billing or enabled ingestion is added.
Remote tracking/publication is deferred under the user's local-commits-only instruction.

## Physical identity versus attribution

PhysicalEventKey is (registered producer UUID, source generation, external event key, revision).
Producer registration must uniquely bind the source system, actual provider/account or collector
namespace and its defined measurement stream.
A provider generation is source-owned, not a worker deployment UUID; collector generations include
resource identity/reset epoch. Restore/retry/wrapper/callback must reuse the original key. Event
keys are exact UTF-8, bounded, without control characters or edge whitespace. They are not silently
trimmed, case-folded or Unicode-normalized. Revision is a nonnegative32-bit integer, never a boolean.
The producer registry and adapter define source-specific normalization before this boundary.

Tenant/project/user/run/attempt attribution participates in the fact fingerprint, not physical
uniqueness. The same event attributed to another tenant conflicts; it cannot acquire a second
physical identity merely by changing tenant. PLATFORM has tenant=None and no tenant-owned references;
unknown attribution must not invent an arbitrary tenant. Source registration, reference ownership
and authorization must be established outside this pure component; valid UUIDs alone prove none.

Different revisions or separate provider reports are distinct facts. They do not authorize another
expense for the same economic event: future settlement must correlate attempts, evidence revisions,
corrections and provider/account economic identity. Matching wrapper/callback replay here means
re-delivery of the same canonical source fact and original evidence, not two arbitrary transport
payloads. Later or independent evidence appends a linked fact/proof under its source-defined
identity/revision; never mint a deployment namespace to conceal a conflicting original. An extra
evidence record is not an extra expense. Customer-command idempotency remains tenant
scoped and separate. Cached customer consumption is not another physical provider expenditure.

## Canonical meaning and exact numbers

Key digest uses domain bam.physical-event/v1. Observation fingerprint uses domain
bam.physical-observation/v1 and the existing RFC8785 canonical JSON/SHA256 helper. It covers key,
immutable attribution, UTC source timestamp at microsecond precision, optional canonical evidence
hash, and sorted versioned measurements (unit, exact decimal quantity, quality and semantics).
Category order and insignificant decimal zeros do not change meaning; duplicate meter IDs refuse.
Naive timestamps refuse. UTC normalization freezes the source instant. Receipt time, retry count,
delivery transport IDs and collector deployment names are deliberately absent. Timestamp evidence
at finer source precision needs a separately reviewed representation before any adapter truncates it.

Usage quantities fit NUMERIC(28,9) exactly: at most19integer/9fractional digits after insignificant
zeros. Nonfinite, negative, float or unrepresentable quantities refuse rather than round. Decimal
context cannot change the fingerprint. This bound is for physical usage quantities; monetary amounts,
price precision/currency and cost ledger rules are separate reviewed contracts. A provider field that
does not fit must retain raw evidence and quarantine, not silently round. Cumulative values are
explicitly marked; this component does not sum them or derive billed deltas.

UNKNOWN quantity is None, not0. INCOMPLETE may contain a known partial quantity or None; REPORTED
and ESTIMATED require a quantity. Changing quality, semantics, source timestamp, meter version,
quantity, evidence or attribution on the same key yields CONFLICT. Hashes are identity/integrity
checks, not signatures, authentication or permission to expose raw provider records to tenants.

## Required persistence adapter

classify_replay returns REPLAY or CONFLICT only for equal full keys; different keys are programmer
misuse. The owning repository must atomically arbitrate a global unpartitioned identity registry,
keep the complete key and canonical fact locator, compare stored immutable meaning after unique-key
conflict, and commit quarantine/security evidence for mismatches without writing a second expense.
Do not lose quarantine through exception rollback or ignore changed content with ON CONFLICT DO
NOTHING. Digest collision/full-key mismatch must refuse. No check-then-insert outside a transaction.
Raw identities cannot be tenant-keyed or recycled after restore. Partitioned ledgers must retain
correct locator/FK/retention constraints. Finance/tenant delivery uses durable inbox/outbox and the
reserve/reconcile saga; no cross-database ACID or provider execution guarantee is supplied here.

## Verification and later activation

From server/ run `uv run pytest tests/unit/test_metering_source_identity.py tests/unit/test_canonical.py -q`.
Tests cover replay/attribution conflicts, unknown-vs-zero, timezone/precision, measurement ordering,
namespace/generation/revision, invalid inputs, exact decimal bounds/context, immutability, property
cases and pinned v1 golden vectors. Focused checks do not establish a durable registry, role/RLS,
concurrent SQL uniqueness, provider truth, legal retention, charges or server recovery acceptance.
Before integration: D1/D3 boundary review, registry/account authentication, cross-parent constraints,
SQL conflict/quarantine concurrency, pricing/economic settlement rules and real provider fixtures.
Full localmakecheck and eventual canonical CI remain separate gates. No service is activated here.
