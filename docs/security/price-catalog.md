# Retained financial identity and historical price selection

Status: local-only implementation, **no runtime adapter enabled**. This extends
[exact usage estimates](historical-usage-pricing.md) with durable evidence. It does
not authorize provider dispatch, settle expenses, release reservations or bill customers.

## Ownership and records

Migration `0088_price_catalog` follows local `0087_metering_ingress`; neither number
is reserved for upstream. Before integration compare fresh migrations and resolve
lineage with schema owners; do not copy this local chain over another writer's head.

Three private finance-authority tables live in the control database:

| Table | Identity and retained fields | Constraints/access |
| --- | --- | --- |
| `financial_accounts` | UUID; provider; nonsecret external account reference; verification evidence SHA; creation time | Unique provider/account namespace, immutable including ID; no tenant in identity |
| `usage_price_versions` | UUID; account FK; actual model; currency; UTC half-open validity; canonical price JSON/fingerprint; creation time | Immutable; exact composite reference key; account/model/start index; no automatic latest selection |
| `dispatch_price_bindings` | Global attempt UUID; nullable tenant FK; exact price/account/model/fingerprint FK; frozen pricing instant; full attribution; creation time | One immutable binding per attempt, independent of tenant; tenant/time/attempt index |

`financial_accounts` is historical namespace evidence, **not an account-enabled flag,
credential or wallet**. Its verification hash references retained nonsecret evidence;
it cannot verify that evidence by itself. Enrollment and account eligibility/revocation
need separately reviewed administrative adapters and audit. Do not guess a financial
account from a producer stream label or deployment identity. Producer-to-financial-account
mapping and economic event reconciliation remain a later explicit contract.

The ordinary application role and PUBLIC have no grants to these tables. The current
prototype uses the schema owner for controlled catalog operations; a least-privilege
finance writer/reader role split and authenticated administration remain activation
gates. No tenant API exposes raw catalog rows. Vendor pools and tenant database
credentials must never gain catalog-writer authority. PostgreSQL ownership/superuser
can change triggers: this is not external tamper-proof custody.

All records are append-only: update/delete/truncate refuse, including account renaming
and historical price changes. Correct account evidence or pricing with new reviewed
versions and explicit successor mapping; never reset old identities. No default
retention expiry or purge is enabled. Tenant deletion may require restricted attribution
pseudonymization under an approved financial/audit retention policy; these immutable
rows and tenant RESTRICT references deliberately block blind cascading deletion.
Resolve lawful retention, holds and deletion procedures before production activation.

## Transactions and trusted authority

[Repository](../../server/api/sbam_api/accounting/repository.py) requires a dedicated
clean finance Session. Publishing locks the registered account, inserts idempotently,
then re-reads the winner and validates the complete canonical document and projections.
Same version UUID with changed contents refuses. Rule order and numeric display scale
are canonicalized; compare fingerprints, not input tuple order.

Dispatch capture resolves a mandatory `DispatchAuthorization` from immutable dispatch
lineage **before SQL**. A pre-existing finance transaction or an authority callback
using that transaction refuses. Authority must bind the exact account/model/price hash/
pricing instant and attribution; a browser tenant claim or generic boolean is insufficient.
Tenant attribution must include the exact attempt. Platform attribution remains explicit
and contains no tenant-owned references.

Order for these new paths only: account SHARE, immutable price read, attempt INSERT and
its parent FK locks. A conflicting attempt insert waits; after the winner commits a fresh
read must match the complete original selection, attribution and instant. Changes refuse
rather than produce a second tenant-keyed record. This is not a global lock rank for BAM's
existing admission/approval/executor paths. No remote call occurs under these SQL locks.
Commit the capture before a later adapter even considers dispatch. A crash before commit
leaves no binding; after commit/lost ACK, identical replay returns the original binding.
A binding does not prove a call occurred, nor does it grant an active tenant/session,
credential, quota or account budget. Those gates must be rechecked by the dispatch saga.

The exact price foreign key and insertion trigger enforce the SQL projections and validity
interval. The repository reconstructs and hashes the complete stored document before use.
PostgreSQL does not recompute the JCS fingerprint in this migration; a privileged owner
can insert malformed initial evidence, but repository retrieval rejects it. Do not claim
SQL alone authenticates price contents or provider truth.

There is no cross-database transaction here. The later global financial hold vs tenant
admission saga still requires durable reservation/reconciliation, outbox/inboxes and an
uncertain state. No RPC under tenant locks and no implicit financial settlement occur.

## Recovery and migration acceptance

Back up these records with the producer/economic identity registry and retained price
source documents. Restore into isolation with dispatch/outbound disabled; reconcile
external recovery/revocation/deletion high-water before replay or release. A restored
attempt binding or old credential is not permission to call a provider again. These
records do not replace independent recovery custody or provider/invoice reconciliation.

Migration is additive, no data backfill or live DDL. Empty downgrade is reversible.
Any retained namespace, price or dispatch row refuses downgrade after NOWAIT exclusive
locks; do not erase evidence to make rollback pass. Application rollback must keep the
new private tables and disable adapters. Migration renumbering and owner review are
required before integrating the local stack.

Focused unit and owned scratch-PG tests cover canonical retrieval, immutable replay,
authority/mismatch refusals, real role denial, guards, a confirmed PG blocking barrier,
metadata drift and empty/nonempty rollback. The concurrency observer clears its
[PostgreSQL statistics snapshot](https://www.postgresql.org/docs/16/monitoring-stats.html)
before polling for a newly connected waiter; it requires a real `pg_blocking_pids`
barrier and retains failed attempts. Logs, source hashes, limits, container and
volume cleanup live in the external database task evidence directory. SQLite unit tests
are not evidence of PostgreSQL triggers or concurrent locks. Full local `make check`
is **NOT RUN**; no actual gateway/provider, Keycloak, tenant broker or restore was tested.

Before activation: exact schema/D1/D3/security review; durable source-document retention;
authenticated account enrollment and dispatch authority; restricted runtime roles; verified
producer/account/economic mapping; ledger and reservation saga; old/new writer compatibility;
server crash/ACK/recovery tests; then full checks on the integrated tip. Keep commercial
billing disabled. No live data was purged, repriced or migrated by this milestone.
