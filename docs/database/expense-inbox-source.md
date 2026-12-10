# Retained expense source adapter (D10 partial)

`consumer_inbox.repositories.expense_source` bridges the existing private actual-expense
ledger to the durable tenant consumer inbox. It is disabled SQL-only plumbing: no subscriber,
runtime grants, provider verifier, financial wallet, customer usage/charge, route or new schema.
It does not replace or modify the preserved expense implementation or its posting semantics.

The trusted component must supply an enrolled immutable consumer ID and fixed tenant and
financial-account scope. `ExpenseConsumerConfig` is an internal value, not an authenticated
principal or permission token. Never build it from delivery fields, an actor UUID or arbitrary
Session.info. Actual SQL purpose/role exposure, component enrollment and source-verifier trust
must be approved before activation. The generic worker/read role has no new table access.

The reader requires a clean, active caller transaction. It selects the exact EXPENSE_POSTED
outbox record through its posting, economic event, original accepted observation, original
corroborating receipt and immutable producer/financial-account binding. Tenant/account filters
are in that SQL query. Missing, wrong-kind, platform-scoped, mismatched or inconsistent source
fails before any inbox/effect write; it cannot be relabelled as the configured tenant. The
current tenant-only inbox deliberately needs a separate approved platform-consumer design.

The adapter revalidates source-key identity, canonical observation fingerprint, original
attribution/evidence linkage, original receipt/verifier association, statement fingerprint,
exact signed delta and initial/predecessor amount/revision consistency. It reconstructs the
existing ExpenseStatement and reuses its fingerprint and exact money helpers. A signed delta
can need NUMERIC(29,12); the fingerprint derives its integer units from the two NUMERIC(28,12)
amounts rather than narrowing it. These checks detect inconsistent retained data, not a forged
invoice or malicious database owner. They do not authenticate custody bytes or prove a real
external verifier. Accepted historical posting consumption is not new provider ingestion.

Physical delivery identity is the immutable POSTING ID, domain-separated as
`bam.expense-posting/v1`, under the original posting observation's producer. Producer identity
is read from retained SQL, never supplied by a wrapper callback. Corrections have distinct
posting IDs; many corroborating raw observations for one posting do not create extra effects.
Observation/report IDs and posting IDs are deliberately different economic/measurement layers.
No new measurement producer is enrolled by constructing this internal PhysicalEventKey.

The projection fingerprint binds immutable event/posting identity, existing statement hash,
exact before/delta amounts, verifier version and original observation fingerprint. It excludes
outbox retries/dispatched_at, transport delivery UUIDs, additional corroborating receipts and
the event's mutable latest_sequence/latest_revision/net_amount. Thus a later correction must
not change an old posting's replay identity or cause the original full amount to post twice.

The effect callback receives the immutable retained source and the SAME Session/root through
ConsumerInbox. It must acquire any financial/domain parents in the reviewed order BEFORE inbox
entry, keep current authority and budget checks through final flush where required, and write
its projection/audit/outbox in that same unit. This adapter performs no RPC and grants no actor
authority. Normal callback commits remain refused; partial effects/receipts roll back together.
Cleanup uncertainty requires owner rollback and Session disposal, never delivery ACK.

Effect ordering is consumer-specific: if correction sequence2 arrives before sequence1, a
stateful wallet/projection must defer without committing a receipt until its predecessor is
applied, or use a separately reviewed commutative projection. The inbox gives at-most-once
committed SQL effects per posting/consumer, not ordered delivery or exactly-once external calls.
Its source trust is the retained ledger, not caller-provided ExpenseResult/verification booleans.

Recovery preserves posting/outbox/receipt IDs, raw identities and evidence. Rollback must retain
new facts. A restored old consumer receipt is not permission to refund unknown provider exposure
or resend mail; external high-water, reconciliation and outbound-disabled recovery still apply.
No retention/deletion job or purge is introduced. Per-consumer read exposure and financial roles,
real verifier/evidence custody and actual provider coverage remain activation gates.

Focused SQLite tests exercise exact replay, corroborating reports, mutable transport changes,
later correction and signed-delta accumulation, wrong tenant/account, source corruption,
platform refusal, caller rollback and callback commit refusal. PostgreSQL counterparts are
prepared for the independently owned canonical fixture; their results are recorded separately
when actually executed. Synthetic economic verification never counts as provider acceptance.
