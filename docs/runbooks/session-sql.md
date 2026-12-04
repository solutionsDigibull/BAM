# Customer session SQL adapter preparation

This local slice is disabled. `identity/session_sql.py` currently supplies strict row
decoders only. It does not create an engine, query, lock, enroll, consume a challenge,
authorize a request, or commit. Models are not imported by discovery or migrated.

`decode_snapshot` requires exact tenant/actor/admission/project/context relations and
valid policy/timestamps. It preserves a well-formed revoked admission, terminal lease,
or superseded generation so the coordinator can persist the appropriate refusal.
It rejects deleted or contradictory state rather than silently recreating enrollment.
The future SQL query must scope and lock these rows under the effective authority guards;
decoding a supplied ORM object does not establish authenticated caller identity.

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

Unit tests use constructed ORM records and are decoder proofs only. SQLite model tests
are relational-shape checks. Neither proves PostgreSQL role/RLS/locking/durability or real
Next.js/Keycloak login, logout, copied URL, refresh or recovery acceptance. Full make check
has not run for this preparation. No credentials or live SQL access are needed to run it.
