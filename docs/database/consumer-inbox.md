# Durable tenant consumer inbox (D10 partial)

Private local revision `0093_accounting_inbox` follows `0092_user_sessions`, allocated by
integration owner49eb21. This number is not reserved upstream. No runtime grants, subscriber,
provider verifier, financial adapter or enabled route is added. Production activation remains
blocked on the agreed authority/role protocol and exact PostgreSQL qualification.

Two owner-only retained relations are introduced. `consumer_receipts` has UUID primary key,
enrolled consumer UUID, canonical physical source identity digest, original source fingerprint,
nonnull tenant RESTRICT FK, PENDING/APPLIED state, effect evidence digest and creation time.
UNIQUE(consumer_id,source_identity) excludes tenant attribution: delivering the same physical
source fact under another tenant cannot create a second effect. `consumer_conflicts` retains
the accepted receipt FK, claimed tenant RESTRICT FK, rejected source fingerprint and time;
its unique receipt/claimed-tenant/fingerprint prevents duplicate quarantine rows. Both have
tenant/created_at indexes. There is no new financial identity, customer billing or expense
posting. Platform-scoped deliveries are deliberately unsupported by these tenant-only tables.

The existing PhysicalEventKey/canonical hash implementation is reused. A redelivery/restore
must retain the original producer, generation, event key and revision. Transport IDs, restarts,
price versions and changed tenant attribution must not mint new event identities. A consumer
ID identifies an enrolled effect/projection, not a fresh deployment. Observation revisions
may legitimately drive separate correction effects; the economic ledger must still arbitrate
the underlying economic identity. Inbox deduplication cannot replace that ledger arbitration.

`ConsumerInbox.consume` requires a clean, active caller root. An existing joined-command
business savepoint is supported: the inbox nests its own savepoint and pins the exact parent,
root and connection. Later rollback of the joined business savepoint removes both receipt
and effect while leaving the outer root available for security-only denial. Acquire current
authority and required financial/domain guards first on that SAME connection; flush staged
security changes before entry. The inbox does not acquire those guards or treat Delivery as
proof. Its source values must come from an authenticated immutable outbox/fact adapter, not
untrusted user input. Each specific consumer must define rank-compatible locks and current
grant/postwait/final-flush checks. No callback may acquire a lower-ranked parent guard.

Inside one savepoint the unique pending receipt arbitrates concurrent delivery. PostgreSQL
conflicting inserts wait for the winner and reread it after the wait. Exact APPLIED matches
return retained evidence without invoking the effect. Changed tenant/fingerprint produces a
QUARANTINED result and retained conflict, never an exception that silently discards quarantine.
The caller must commit this result before acknowledging; caller rollback removes the conflict.
No generic actor/tenant can inspect these internal cross-attribution quarantine records.

For a new delivery, the trusted SQL-only callback writes its projection, domain audit/outbox
and returns a canonical digest binding exact effect identity/revision. Completion and effect
commit together. Callback failure or invalid digest rolls back the savepoint; caller rollback
removes both. Normal Session.commit during the callback is refused before publication. The
underlying root is pinned and checked after the callback/flush/completion. Low-level connection
transaction escape is unsupported and produces commit UNKNOWN, never safe retry permission.
The callback must not commit, rollback, close, switch connections, run RPCs or alter transaction
ownership; this is a trusted-code protocol, not a SQL privilege sandbox. Existing command
roles/approved stored entry must enforce actor authority independently. No financial use is
enabled until the full protocol and actual-role exposure pass review.

PostgreSQL guards permit only PENDING insertion followed once by APPLIED with immutable source,
scope and time. Deferred completion checks prohibit committing a pending receipt, including
direct SQL claims that omit completion. Receipts/conflicts cannot update meaning, delete or
truncate. Quarantine must differ from an APPLIED winner. No customer data bodies are stored;
digests require protected original evidence custody to be useful. Migrations refuse unreviewed
nonowner default ACL grants, target collisions and a busy Tenant parent. The known 0068
sbam_app table default is removed from these two tables inside the same DDL transaction,
before visibility; owner-only table ACLs are checked afterward. Other tables/global defaults
are unchanged. No repair/adoption or purge.
Downgrade locks both tables NOWAIT, refuses any retained evidence and uses no CASCADE, so later
consumer dependencies also refuse. No table partitioning is introduced before measured need.

Crash handling: precommit failure retries original delivery after confirmed rollback;
postcommit lost ACK replays the original receipt; unknown commit first reconciles receipt and
effect evidence on a new verified root. Restored old SQL may lack a receipt for an already
emitted provider effect: externally retained economic identity/high-water reconciliation and
outbound-disabled restore remain mandatory. This inbox performs SQL effects only; a provider
call or Temporal/email delivery needs a subsequent durable outbox with its own recovery saga.
Owner leases, timeout or absent acknowledgement never refund uncertain provider exposure.

Validation: focused SQLite cases exercise rollback, exact replay, changed-tenant/payload
quarantine, commit refusal, source revisions and unsupported raw commit UNKNOWN. SQLite lacks
the PostgreSQL deferred trigger and is explicitly not proof of it. The real joined coordinator
is separately exercised with its synthetic authority fixture for allow and late denial;
these establish savepoint composition, not actual grant enforcement. Ten canonical PostgreSQL
cases are prepared for an independently owned fixture: upgrade/check/empty roundtrip and ACL,
pending-commit rollback, retained downgrade refusal, concurrent winner wait/replay, immutable
update/delete/truncate, default-grant refusal, busy-parent atomic refusal and outer business
rollback retaining a security-only root. They are NOT RUN
while Claude's owned PostgreSQL regression is active. No full make-check/production claim.
