# Customer session SQL adapter preparation

This local slice is disabled. `identity/session_sql.py` supplies strict row decoders.
`identity/repositories/session.py` adds scoped locking reads, but neither component creates
an engine, enrolls, consumes a challenge, authorizes a request, or commits. Models are not
imported by discovery or migrated. No actual authority-guard provider is supplied.

`decode_snapshot` requires exact tenant/actor/admission/project/context relations and
valid policy/timestamps. It preserves a well-formed revoked admission, terminal lease,
or superseded generation so the coordinator can persist the appropriate refusal.
It rejects deleted or contradictory state rather than silently recreating enrollment.
The future SQL query must scope and lock these rows under the effective authority guards;
decoding a supplied ORM object does not establish authenticated caller identity.

`GuardedSessionReader` requires an already-open PostgreSQL transaction and a trusted
`AuthorityReadGuard`. Before and after each read it refuses ended/replaced transactions,
changed or per-table split binds, nested transactions, failed sessions, pending ORM writes,
tenant-context changes and the existing bypass flag. The exact session-info tenant must
already be bound; constructing its TenantScopedRepository instances cannot silently
rebind the connection. Session info is a consistency check, not trusted tenant identity:
the required guard must verify actual execution role/tenant mapping and current authority
locks independently. No no-op production guard is provided.

The reader peeks only a scoped lease's parent locator, then locks admission before lease,
rereading the locator and exact client/context/issuer/subject/IdP sid with populate_existing.
Missing or foreign records never create enrollment. It disables autoflush for each read.
The caller still owns transaction and connection cleanup; reader.close only invalidates
this reader and does not release locks. These selected session-row locks do not establish
a universal authority/domain lock rank. The guard must hold compatible *outer* transaction
locks, enforce bounded SQL timeouts and cover every grant/revoke/status writer. A reader
cannot attest a row lock that a previous savepoint rollback already released.

Nested business staging is intentionally outside this reader's contract. A future joined
command must read under outer guards before staging, roll back/reconcile the savepoint,
refresh identity state, and then perform its final security evaluation through a reviewed
composition; do not assume these read methods implement that transaction protocol.

`decode_journal` accepts only scoped allow/deny history with consistent outcome/reason,
complete caps, fingerprint shape and retention fields. It returns REPLAY, which cannot
authorize a new action. A row object does not prove that its transaction committed. The
future adapter must read committed exact operation history, reconcile unknown commits,
and reject changed intent. No user, IdP or provider payload is accepted by these decoders.

The existing coordinator is an isolated security evaluator. Do not call it, commit its
ALLOW, and later perform business SQL. A critical command needs a separate joined unit
of work holding live global/principal/tenant/project/session guards through domain state,
audit, journal and outbox commit. Tentative business rollback on late refusal must retain
the outer security locks and committed denial; actual PostgreSQL savepoint/flush/FK and
all-writer barriers remain mandatory. No RPC or object streaming under SQL locks.

The initial co-located authority design is compatible with the ports, not an approval of
all writer paths or fixed-role RLS. External recovery permits remain independently leased
and are never inferred from restored SQL. Private objects still require current-session
owner/reference authorization; existing signed bearer URLs remain a separate blocker.

Next migration is intentionally not generated: private local 0088 was reserved only after
the DB task's frozen bdfbdac8 / 0087 accounting prototype stack. That stack is unapproved and
is not silently imported as an auth dependency. Select and review an integration base,
renumber after fresh upstream, and prove one reversible migration before model discovery.
No upstream number reservation, deployment, runtime role grant, or activation is implied.

Decoder tests use constructed ORM records. Reader tests use a mock Session and actual
PostgreSQL statement compilation: query scoping/order, guard calls and lifetime refusal
are wiring proofs, not actual row-lock/role tests. SQLite model tests are relational-shape
checks. None proves PostgreSQL role/RLS/locking/durability or real
Next.js/Keycloak login, logout, copied URL, refresh or recovery acceptance. Full make check
has not run for this preparation. No credentials or live SQL access are needed to run it.
