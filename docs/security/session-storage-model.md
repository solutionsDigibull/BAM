# Customer session storage model (local preparation)

These definitions prepare persistence for the customer session policy and transaction ports. They are not registered in model discovery, migrated, granted to a runtime role, or used by an authentication route. Their presence does not enable durable enforcement. The existing login and provisioning authority remain unchanged.

The five tenant-owned records separate security epochs, issuer/subject/IdP-session admissions, client/context leases, one-use challenge candidates, and committed operation results. Admissions and leases have composite tenant/actor foreign keys. Lease context is non-null even for tenant-wide access, so a NULL-distinct unique index cannot admit duplicate tenant-context leases. Admission binding bytes are bounded for an ordinary PostgreSQL B-tree index. Explicit result columns and closed policy reasons avoid a generic token/payload journal.

The security epoch is independent of User.row_version: normal login/profile updates change the latter. Neither an ORM counter nor a restored SQL epoch supplies recovery authority. All effective tenant lifecycle, principal eligibility, grants, project security state, session state and approval authority must share the same authoritative SQL transaction boundary. The external recovery permit remains mandatory and separate.

Definitions constrain cross-binding, positive generations, cumulative time caps, clock ordering, challenge windows, complete ALLOW results, retention fields and terminal flags. Replaying a recorded result never gives a fresh authorization. Challenge rows currently represent reauthentication for a known admission, not anonymous login enrollment or proof of nonce consumption. Only the later locked adapter may verify and consume a challenge.

## Acceptance still required

- Coordinate the one next migration after the DB task's local chain; import discovery only with that migration and empty/nonempty reversible upgrade/drift tests.
- Enforce monotonic epoch/generation changes, immutable bindings and journal history, terminal state preservation and protected deletion at PostgreSQL level. `deleted_at IS NULL` only prevents soft deletion; it does not prevent hard DELETE or owner DDL.
- Grant narrow fixed execution roles, enforce FORCE RLS without caller-controlled bypass and prove role/context reset after rollback and connection reuse.
- Integrate every security writer, including grant demotion/re-promotion, deactivation, project membership and provisioning, using a reviewed actual/implicit lock graph. No RPC under SQL locks.
- Prove authorization and sensitive business writes in the same guarded unit of work. A separate security transaction's ALLOW is not a permit for a later business commit.
- Prove enrollment, challenge consumption, revoke-versus-touch, replay, unknown commit, post-wait clock/expiry and stale-copy fencing using actual PostgreSQL roles and barriers.

SQLite tests exercise only relational shape and local CHECK/foreign-key behavior. They do not establish PostgreSQL index behavior, RLS, locking, triggers, custody, recovery, private-role safety, or product login acceptance. Full make check has not run for this local preparation. No live schema, role or account is changed.
