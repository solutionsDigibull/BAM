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
safe NOLOGIN owner separate from bam_guard_owner, with neither incoming nor outgoing
role memberships. A member of the owner could SET ROLE and alter RLS, so any such
membership refuses preparation and application. Preparation changes no policies and uses
a trusted search_path inside its savepoint, restoring the caller path before return.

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
Caller lock_timeout, statement_timeout and search_path are restored on success; savepoint
rollback restores them on failure. Local timeouts bound statements, not fleet capacity.

A target with no existing permissive policy refuses by default. The operator must name that
exact target in deny_all_acknowledged during preparation to permit intentionally deny-all
state. The canonical per-table acknowledgements are included in the reviewed fingerprint;
changing them invalidates the record. No positive policy is created. A permissive policy
being present does not prove availability for every caller or migration/data-fix role.

Fingerprint scope excludes table/column ACLs, triggers, defaults and transitive policy
function/operator dependencies. Separate privilege, actor/project/private/redaction and
source-owner gates remain required. Role-membership/owner/privileged DDL changes must be
frozen under the protected maintenance procedure through outer commit; table locks are no
claim of serialization with arbitrary cluster-wide role administration.

Local qualification: twenty-three admission tests plus twenty-two catalogue tests and sixty
actual PostgreSQL cases pass (105 total, 13.37s, zero failures/errors/skips). Ten batch cases
cover actual tenant visibility, outer/late rollback and lock release, metadata drift,
incoming-owner-membership refusal (with a real SET ROLE/ALTER RLS negative control), caller
settings on success/failure, bound deny-all acknowledgement and untrusted hash-function
namespace refusal. Other cases rerun existing role/policy/privilege regressions.
Ruff/Black/strict mypy pass on the three code/test files. The earlier lock-release test's
self-read-lock failure remains retained separately; passing counts are not summed across
repeated runs. All owned scratch resources were removed.

This is a two-table synthetic maintenance fixture, not a production drain or full71-table
rollout. Full make check, independent exact-source recheck, actual maintenance-role grants,
production caller closure and hosted activation remain open. No live DDL is authorized.
