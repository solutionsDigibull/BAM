# Protected fixed LOGIN registry and sessions

Local implementation slice D02. This module is not imported by startup, does not change
existing pools/GUC policies and does not activate any application route or install roles.
It selectively ports fc509503 without that checkpoint's private accounting ancestors.
The existing database and all applied migration history remain intact.

`install_registry` installs into a clean isolated database using an explicitly approved
maintenance transaction and a pre-created clean `bam_guard_owner` NOLOGIN role. It refuses
an existing schema or an unsafe/missing owner. It also refuses an owner with unrelated
objects or pre-existing default ACLs; unknown earlier grants cannot be adopted silently. It never creates/reads passwords. A later
owner-reviewed migration will allocate its revision from fresh canonical upstream; no
private 0084–0088 revision is reserved by this slice.

The protected mapping binds immutable actual role OID + name, tenant, generation and
purpose (`read`, `job`, `command`, `private`). The default purpose is read, not human command.
Table rows and append-only operation receipts contain no secret. Only the guard owner and
explicit maintenance caller can register or retire; PUBLIC EXECUTE is revoked on all
functions, including trigger routines. Runtime gets only schema USAGE and the no-argument
mapping helper; it gets no raw map/event access or human/private procedures from enrollment.
A role must be an unprivileged LOGIN with no memberships or relation/schema/routine/database
ownership. The helper checks those conditions again on every lookup, using `session_user`,
not the SECURITY DEFINER's `current_user`, and a fixed catalog search path.

Mappings cannot be reassigned/reactivated/erased; rotation uses a distinct role/generation.
Retirement and its event commit together. Exact operation replay is idempotent; different
contents/operation identities conflict. A concurrent first enrollment may require a fresh
transaction to resolve the winner after unique arbitration; no blind automatic retry or
false commit acknowledgement. The owner is trusted and can administer its own objects;
this mechanism does not contain a PostgreSQL superuser or compromised role-creation admin.

The helper takes a SHARE mapping-row credential guard held until transaction end. Lifecycle
retirement takes UPDATE and waits for previous credential-guard holders. A credential guard
is acquired before authority rank R0 and never acquired after domain locks; lifecycle
registry writers do not acquire business authority/domain locks. After retirement commits,
new helper lookups deny; already-admitted external calls still require actual drain/cancel
acknowledgement. Mapping expiry refuses later lookups and does not recall earlier SQL or
external bytes. Use authoritative primary transactions, not read-only standby transactions.

`PrincipalSessions.open(binding)` issues a <=60-second, verify-full endpoint capability
outside SQL, validates actual login/database/generation/purpose before exposing the Session
and at each new root transaction, uses NullPool and a bounded process semaphore, then closes
terminally. No warm connection per inactive tenant and no SET ROLE tenant switch. The issuer
must be purpose-restricted: a generic read/job component cannot obtain command/private login
capabilities. A purpose is a SQL service boundary, not human authentication or current grants.
The auth owner must join its guarded adapter/business/audit/outbox in the SAME Session and
transaction; no returned ALLOW used as a later capability. Existing all-writer integration,
raw critical DML denial, private content and actual supporting services remain separate
acceptance requirements.

Lifecycle completion additionally requires an explicitly privileged adapter to disable
LOGIN, evict issued/checked-out capabilities, drain or terminate exact owned backends and
fence stale jobs. Password change alone is insufficient. No routine here claims to create
that external broker/custody adapter or global cross-process connection budget. Keep vendor
pools separate. No production capacity, live catalog, real TLS or deployment claim follows
from scratch PostgreSQL role tests. No automatic production fallback to the old universal
runtime identity is permitted when the new route is enabled.

Default-ACL regression: schema-scoped REVOKE cannot remove globally inherited PUBLIC
EXECUTE defaults. Installation therefore revokes the dedicated guard owner's global
function default, and explicitly revokes current functions in the same transaction. The
actual-role test creates a later function AS that owner and requires EXECUTE denial. See
[PostgreSQL16 default privileges](https://www.postgresql.org/docs/16/sql-alterdefaultprivileges.html).

Postwait credential boundary: each root checks capability time before AND after actual
principal verification, and refuses an observed backward clock. A failed root admission
permanently refuses that open scope, even if its caller catches the error, rolls back and
restores a clock. Opening a new scope still requires fresh issuer/current database checks.
The server helper acquires its SHARE row guard first, rereads role flags, then checks state
and clock/expiry after the wait; a rolled-back competing retirement cannot return an expired
old row. Tests exercise that actual row wait and privilege drift while blocked. No host
clock is changed; backward-clock tests use controlled unit clocks, not a hosted fault claim.

Definer routines pin `search_path=pg_catalog,pg_temp`, with temporary schema explicitly last
and qualified clock types. See [PostgreSQL16 definer safety](https://www.postgresql.org/docs/16/sql-createfunction.html#SQL-CREATEFUNCTION-SECURITY).
The policy installer checks that exact trusted namespace order before adopting the helper.
This does not certify arbitrary other current helper/view/default grant paths.

The provider initializes `session.info['tenant_id']` and the exact fixed-principal binding
only after SQL verification, rejects rebinding/bypass bookkeeping at a new root, and fixes
transaction-local search_path/row_security. The tenant value is compatibility bookkeeping,
not GUC authority or human authorization. A final instance after_begin check runs after
class callbacks; business savepoints retain their already-admitted root guard. External
recovery permit acquisition remains before open; the auth adapter adopts the existing root.

Connection allocation: all PrincipalSessions objects share a process-wide hard ceiling of32
admitted opens, including capability issuance and cleanup. This is a safety ceiling, not an
approved deployment allocation. Inject the SAME `PrincipalConnectionBudget(limit=...,
per_tenant_limit=...)` into every purpose/provider sharing a lower process allocation;
separate instances cannot enforce a lower common budget. Per-tenant accounting combines
purposes/generations and removes idle entries. Nonblocking refusal issues no credential or
connection. Exceptions and cleanup release slots. Construct budgets/providers after fork;
copied parent counters refuse. Actual deployment must budget all API/worker processes and
vendor/migration/admin connections together. This is not a cross-process allocator and
activates no existing pool, credential issuer or route.

Policy composition: default installation creates only the restrictive tenant barrier.
Existing owner/project permissive predicates continue to determine eligible rows. A table
without any permissive policy remains deny-all. The optional `positive_entry=True` is only
for a separately reviewed fresh policy set: the installer refuses every existing permissive
policy before adding a positive tenant entry. It cannot infer human or private-object
authority from the tenant login. Review future permissive policies and SQL privileges as
one composition; a tenant-only permissive predicate must never bypass owner/project guards.

Connection cleanup: the provider owns the checked-out Connection independently of Session.
It removes per-scope listeners, attempts rollback/close, invalidates on failed cleanup and
explicitly closes that Connection before disposing its Engine. Engine disposal alone is
not proof that a checkout was closed. If closure cannot be verified, local, shared and
process admission remain counted and further admission at the affected cap refuses.
There is no request-controlled unpoison/reset API; recovery requires verified operator or
process lifecycle handling. Cleanup failures raise redacted PrincipalCleanupError with
connection_closed/capacity_retained, or preserve the initiating exception with a fixed
cleanup note. A verified closed checkout may release capacity even when disposal fails;
the cleanup error is still reported. No global server-backend cancellation guarantee is
inferred from this client-side resource boundary.
