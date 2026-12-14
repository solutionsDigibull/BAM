# Verified actual expense ledger

Status: **local implementation, disabled adapters**. No customer billing, payment,
entitlement, quota release, provider dispatch or live schema rollout is enabled.
[Historical estimates](historical-usage-pricing.md) and [price bindings](price-catalog.md)
remain separate from actual expenditure. Missing provider usage remains uncertain;
this ledger accepts no estimate-as-actual or default-zero settlement.

## Authority and economic identity

`ExpenseStatement` names an immutable financial account, stable economic generation/key,
externally verified nonnegative revision, accepted observation, full attribution, currency,
exact target total, REPORT/CORRECTION/CREDIT kind, economic-evidence SHA and expected
ledger sequence. Source revision must come from retained provider/invoice ordering or a
reviewed durable reconciliation decision. Never assign it from callback arrival order,
process boot, SQL restore time or a fresh random ID. Without reliable revision ordering,
quarantine/reconcile rather than automatically replace the current expense.

`ExpenseVerification` must bind the exact statement fingerprint and accepted raw-source
fingerprint to a versioned verification procedure. A real adapter must verify the amount,
currency, coverage, account ownership, event identity, revision and evidence linkage;
a typed object or hash is not verification. It resolves before finance SQL. The repository
rejects pre-existing finance transactions and verifier callbacks using that transaction.
No remote request or tenant database scan belongs under account/event locks.

A retained `ProducerFinancialBinding` maps each authenticated raw producer to the financial
account, using nonsecret verified evidence. Stream names and tenant claims cannot infer
that mapping. Producer deactivation does not erase old invoices or prevent reconciliation
of already accepted evidence. Account eligibility/credential/dispatch authorization remains
separate. The current writer is the schema owner, for this disabled prototype only; precise
finance-role grants and authenticated enrollment/administrative audit remain activation gates.

Economic uniqueness is **account + generation + economic key + verified revision**.
Tenant, producer stream, raw observation UUID, callback receipt and deployment are excluded.
The same verified statement from another accepted wrapper/source links evidence to the
original posting. Different attribution or currency under an existing economic key is
quarantined, never a separate tenant-keyed expense. Raw reports and statements must not
combine overlapping provider parent/child totals or duplicate BYOK liabilities. That
adapter-specific coverage proof remains unimplemented.

## Tables, ownership and transactions

All six new tables are private finance control-plane records. Ordinary `sbam_app` and
PUBLIC have no access. They do not expose tenant dashboard data; future publication must
use explicit redacted consumption/allocation projections and independent authorization.

| Table | Purpose and integrity |
| --- | --- |
| `producer_financial_bindings` | Immutable producer-to-financial-account namespace/evidence; both parents RESTRICT |
| `expense_events` | Global economic key, immutable currency/full attribution, tenant FK, latest sequence/revision/net; tenant/time index |
| `expense_postings` | Append-only revision, sequence, accepted observation, canonical economic fingerprint/evidence/verifier, exact before/target/delta; unique event/revision and event/sequence |
| `expense_receipts` | Immutable posting/accepted-observation links and raw fingerprint/verifier; duplicates cannot add expense |
| `expense_conflicts` | Durable quarantined statement, reason and first raw-source reference; dedup by economic key/revision/fingerprint/reason |
| `expense_outbox` | Exactly one posting or conflict; one outbox record per fact; immutable meaning, monotonic delivery attempts/first acknowledgement |

The repository locks account SHARE, then the economic event. Competing initial event
inserts use the global unique key, then re-read the winner. Posting revisions and projection
changes happen under the event lock. Full immutable scope/currency checks precede updates.
Identical existing revisions return the original posting even after newer corrections;
old evidence never rewinds the projection. Changed contents for the same revision record
quarantine. A new revision must exceed the latest verified revision and match the current
optimistic sequence. Stale sequence returns committed quarantine; a later retry with a
fresh expected sequence may post without deleting that refusal evidence.

A new target replaces the economic event's net total through an **append-only delta**;
it is not added as a second full charge. Signed target totals have exact `NUMERIC(28,12)`
bounds. Negative totals require explicit CREDIT evidence. A correction can reduce an
expense or reverse a credit; it never automatically credits a tenant budget or wallet.
Deltas use `NUMERIC(29,12)` so moving between signed target extrema remains exact.
Integer arithmetic constructs before/target/delta without ambient Decimal rounding.

Deferred projection-to-posting references require the latest target/sequence/revision to
exist at commit. Posting inserts verify predecessor amount/revision and source/account/
attribution projections; CHECK constraints enforce exact delta and kind/sign. Reciprocal
deferred fact/outbox references prevent commit without delivery evidence. All retained
facts, receipts, source bindings and economic identity refuse mutation/delete/truncate.
Only a monotonic event projection and outbox delivery metadata can change. Privileged
owners can replace triggers; external tamper-evidence custody remains required.

Caller must commit POSTED, REPLAY **and QUARANTINED** before acknowledging delivery.
Authority/source-integrity failures raise and must not be ACKed; public security-event
logging for unauthorized submissions remains a separate required adapter. No network
publication occurs inside the SQL transaction. Consumers require durable inbox dedup
and economic-effect identities; outbox UUIDs alone cannot deduplicate restored reports.

## Recovery, retention and staged migration

Local additive migration `0089_actual_expenses` follows `0088_price_catalog`. Frozen PostgreSQL DDL
was generated from the new metadata then reviewed; it imports no mutable application
models at migration runtime. Compare fresh upstream lineage and coordinate schema owners
before integration; no local revision number is an upstream reservation.

No historical cost backfill, automatic charge or live DDL occurs. Prior float/default-zero
LLM rows cannot establish actual provider expenditure. Backfill requires verified source
records, stable account/event/revision identity, retained pricing/evidence and independent
reconciliation. An additive app rollback keeps retained tables and disables adapters.
Only an empty ledger/source registry can downgrade, under NOWAIT exclusive locks; nonempty
rollback refuses rather than erase economic identity. No retention purge is enabled.

Restore must retain producer mappings, financial identities, accepted raw facts, statement
proof bytes, postings/receipts/conflicts/outboxes and external recovery/deletion/revocation
high-water. Keep outbound disabled until old workers and restored consumers are fenced.
An old SQL snapshot cannot by itself authorize publication or reconstruct external truth.
Tenant deletion must respect approved financial/audit retention and legal holds; current
RESTRICT references deliberately prevent blind cascading deletion. Independent backup,
custody, redacted dashboard publication and tenant-specific restoration remain unaccepted.

## Test and enablement gates

Tests use synthetic verification callbacks, not real provider truth. SQLite tests establish
repository semantics only. Owned scratch-PG tests cover actual role denial, immutable
history, projection/posting/outbox commit constraints, a real concurrent blocking barrier,
wide signed corrections, full metadata drift and empty/nonempty rollback. Full local
`make check` is **NOT RUN**. No Keycloak/broker/object/recovery acceptance is claimed.

Before enablement retain prompts/tests for: real provider wrappers/callbacks/invoices and
coverage/revision proof; source document authenticity/custody; current finance-role grants;
actual failed-verification security events; two competing corrections; crash before/after
commit and lost acknowledgement; inbox/recovery replay; global-account holds vs tenant
admission saga; unknown-spend reconciliation; full server workload/restore and exact-tip
D1/D3/schema/security review. Customer consumption and billing remain separate ledgers.
