# Tenant barrier maintenance batches

This module is disabled maintenance tooling, not an Alembic revision, startup hook, route
or permission to change a live database. It does not create credentials or roles, change
ownership, grant SQL access, backfill records or enable auth callers.

`prepare_tenant_barrier_batch` reads metadata for one to eight explicitly selected tables.
Targets must be distinct, canonically ordered catalogue domains with an actual tenant-barrier
gate and the exact declared tenant locator. Security-authority and platform relations are
excluded, including the eleven auth-owned0085 tables. Unknown/prototype relations refuse.

Preparation requires an explicit PostgreSQL transaction. The returned immutable record pins
the database name/OID and SHA-256 metadata fingerprint: table/schema/owner identity, scope
shape, owner flags/membership, inheritance, existing RLS state and every policy's command,
roles, mode and predicate hashes. No customer rows or raw predicate bodies enter the record.
Tables must be permanent plain tables with UUID scope, no inheritance/partitioning and a
safe NOLOGIN owner separate from bam_guard_owner. Preparation changes no policies.

An operator reviews that exact record and separately establishes actual old-writer drain.
`review_reference` and `writers_drained` are trusted-maintenance attestations, not proof,
signatures, recovery permits or actor authority. There is no public/customer invocation.
Actual source/role approvals, drain and protected maintenance execution remain mandatory.

`apply_tenant_barrier_batch` requires those explicit attestations and the same authenticated
SQL principal (no SET ROLE) on the pinned database. Within a savepoint it acquires every table
in canonical order using ACCESS EXCLUSIVE NOWAIT before making changes, rereads the complete
fingerprint after the locks, and calls the restrictive-only policy installer. Busy, changed,
unsafe or already-installed targets refuse; no table is silently skipped or adopted.

No positive identity entry is added: existing owner/project permissives remain in place;
a table without a permissive stays deny-all. This is tenant fencing, not certification of
those existing predicates or project/private authorization. No role gains SELECT or DML.
Failure rolls back changes and locks acquired after the savepoint. Success retains locks to
the caller's outer transaction end. The helper never commits. An outer rollback restores
the prior policy state; it is not an approved downgrade of a previously committed rollout.
Local statement/lock timeouts bound individual SQL statements, not whole-fleet capacity.

Local qualification: nineteen admission tests plus twenty-two catalogue tests and fifty-five
actual PostgreSQL cases pass (96 total, 13.91s, zero failures/errors/skips). The five new batch
cases verify actual restrictive visibility, outer rollback, policy fingerprint drift,
second-table lock refusal/release and late-installer atomic rollback. The other PostgreSQL
cases rerun existing fixed-principal, policy-composition and privilege-plan regressions.
Ruff/Black/strict mypy pass on the three new code/test files. The initial run's lock-release
test failed because its own postcondition SELECT reacquired AccessShare before the probe;
its full failure log and cleanup are retained, and the corrected test probes first.

Owned scratch resources were removed. This is a two-table synthetic maintenance fixture,
not proof of a production drain or full71-table rollout. Full make check, independent
exact-source owner review, production caller closure and hosted activation remain open.
