# Private physical usage ingress

Migration `0087_metering_ingress` follows `0086_object_source_scope` (renumbered at integration; the deferred placement chain was excluded). It adds registered producer namespaces, accepted
usage_observations, immutable usage_conflicts and a private metering_outbox. No route, provider
adapter, pricebook, ledger posting, quota release, customer-charge/billing or dispatcher is enabled.
Existing llm_calls, caches, reservations and LlmUsage API behavior remain unchanged.

ObservationRepository requires an authenticated producer UUID and immutable attribution authority.
Neither comes from a browser/request field. Producer identity binds the registered source system,
actual account and measurement stream; namespace bindings cannot be changed or deleted. Sources
start disabled. Ingestion refreshes and SHARE-locks the producer so disable and receipt commit have
a defined order. The attribution lookup runs before locking and must consult persisted dispatch/
source lineage, without scanning tenant databases or doing provider I/O inside the transaction.
Valid UUIDs alone do not prove project/user/attempt ownership; the real authority adapter must.

Physical uniqueness is producer+generation+event+revision, with a canonical digest/full-key check.
Tenant attribution is content, not part of physical uniqueness. A changed tenant or payload can
never acquire a second accepted row merely by changing attribution. The canonical payload and
fingerprint reuse the existing identity module; its v1 golden hashes are unchanged. Event receipt
metadata does not alter source identity. The producer catalog/IDs and identity horizon must survive
restore; never mint a deployment namespace to sidestep old keys.

Outcomes: ACCEPTED creates one immutable observation and outbox entry; identical committed receipt
returns REPLAY with the original ID. A different meaning returns QUARANTINED with an immutable
conflict and outbox record, not an exception that would roll back evidence. Missing authoritative
attribution is retained in quarantine rather than guessed as an arbitrary tenant or free zero.
Correct later evidence may be accepted without modifying the historical quarantine. Conflict links
reflect the time of receipt; reconciliations append separate decisions rather than rewriting them.
The existence of historical quarantine is not by itself an unresolved-usage rollup.

The owning activity must commit before acknowledging a transport delivery. It must roll back on
exceptions and retry a fresh unit of work if a serialization/snapshot error prevents a winner being
visible. No blind in-transaction retries. ACK loss replays through stable persisted identities.
Received_at is a local receipt/transaction stamp, not the source's observation time or a provider
commit receipt. Provider truth/authentication and economic reconciliation are not inferred from a
canonical hash or an accepted observation.

The accepted/quarantine record and private outbox mutually reference each other; deferred FKs
require a corresponding event at commit. Each event references exactly one fact. Fact/namespace
history is guarded against UPDATE/DELETE/TRUNCATE; only producer enabled status and monotonic
outbox delivery attempts/first acknowledgement may change. PostgreSQL also checks payload schema,
full-key digest format, projection attribution, source-time binding and bounded source key bytes.
Fingerprint calculation is the trusted Python JCS implementation, not a claim that PostgreSQL
recomputes JCS or verifies provider signatures. Initial privileges are owner-only: sbam_app/PUBLIC
grants are revoked. Actual collector/finance/relay roles need separate explicit scope review.
Normal role bootstrap only refreshes/connects the runtime login; it does not repeat0068's broad
historical table grant. Do not later re-grant all private tables through a generic maintenance step.

Raw facts and conflict payloads contain internal source/tenant/run references; never expose them
through customer dashboards, browser notification handlers or uncontrolled logs. The private outbox
only means a durable source event exists. Its dispatched_at cannot mean all finance/usage/billing
consumers have processed it: each authority needs its own inbox/effect dedup and reconciliation.
Downstream economic dedup must use canonical physical/economic identity, not an arbitrary transport
receipt or a regenerated row UUID. Cross-store restore still needs independent epoch/revocation/
deletion high-water and reconciliation; SQL uniqueness alone does not make an old snapshot safe.

Different provider reports/revisions may both be retained as evidence about the same billed attempt.
No cost is automatically posted for each report. Internal expenditure, customer consumption and
future customer charges remain separate. UNKNOWN remains None, cumulative samples are explicit,
and cached usage is not automatically another upstream expense. The actual price/category evidence
contracts, posting/correction rules, conservative global holds and tenant settlement saga remain
unimplemented activation gates. Existing reservation expiry must not be credited as a new guarantee
that uncertain provider usage has been reconciled.

## Reproduce

From server/ using prepared dependencies:

```sh
uv run pytest tests/unit/test_metering_source_identity.py tests/unit/test_metering_ingestion.py tests/unit/test_canonical.py -q
uv run pytest tests/unit/test_metering_ingestion_postgres.py -q
```

The PG module requires an explicitly owned disposable SCHEMA_CHECK_TEST_DSN plus scratch sbam/
sbam_app roles; it skips without one. It creates/drops only randomized metering_* databases. Tests
cover duplicate/conflicting/first-delivery spoof/unknown mapping, rollback and outbox durability,
namespace/revision/unknown quantities, producer disable, actual PG roles/immutable guards,
concurrent redelivery barrier, schema drift and empty/nonempty downgrade. SQLite tests do not prove
PostgreSQL roles/locks/triggers. Full makecheck, D1/D3/security review, canonical CI and real adapter/
restore/server acceptance remain separate. All publication/remote changes are prohibited currently.
