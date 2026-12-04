# Central identity authority storage

Local implementation follows the approved final ADR76a07c91. Six central definitions in
`identity/central_models.py` extend the auth-owned storage contract without registering or
migrating them yet. Existing Users, roles, memberships, approval IdP sid and all stored IDs
remain unchanged. Keycloak still owns passwords, factors, refresh tokens and IdP sessions.

- `identity_issuers` retains exact issuer URI/config revision/client-policy reference and
  audited lifecycle. No browser-derived alias, email lookup or silent URI normalization.
- `global_principals` owns current global account state and its independent security epoch.
  Ordinary profile/login ORM row_version is never a grant/revocation epoch.
- `principal_identities` maps an immutable issuer/subject pair to one principal. Active or
  retired mappings need verified evidence and audit; no automatic account merge by email.
- `tenant_principal_bindings` connects the exact existing tenant/User composite parent to
  a principal. One-principal-per-tenant uniqueness awaits anomaly adjudication; it is not
  silently enforced on potentially ambiguous legacy data. Missing/ambiguous live bindings
  must deny rather than selecting a convenient first row.
- `global_session_families` records issuer-qualified IdP sid and its exact identity/principal
  FK. Family/principal and complete family/identity snapshots have exact unique parent keys
  for later tenant-admission links. A family tombstone is not a token or cookie store.
- `global_security_operations` records scoped disable/all-device/family commands, immutable
  intent fingerprint, preparation/terminal state, result fingerprint and deferred audit FK.
  Global versus family scope is explicit. A historical result is never fresh authorization.

The existing five customer session models remain tenant-scoped, not a complete global
registry. Tenant admission definitions now require the exact tenant/User/principal parent,
issuer-ID/URI parent and family/principal/issuer/subject/sid parent via composite FKs.
They capture principal epoch, family generation and tenant-binding revision with no
invented default. Those mutable versions are deliberately **not FK targets**: changing a
live epoch must allow revocation to commit while old admissions remain retained evidence.
The live guarded adapter must compare captures with current state, not treat valid FKs as
permission. Family's full immutable snapshot key excludes its mutable generation/state.
These model links remain unregistered and are not installed by the local shape tests.
Live global/tenant/project eligibility,
current grants and session timing must be read under the approved joined guard protocol.
A prior Coordinator ALLOW cannot authorize a later business transaction. No control RPC,
provider request, object transfer, SMTP or Temporal call occurs under authority SQL locks.

## Enforcement and integration requirements

These declarations constrain relation shape, scope, positive revisions, bounded indexed
external strings, state pairs, audited terminal results and retained references. They do
not prove immutable identity, monotonic security epochs, non-reopenable tombstones, audit
content/platform ownership or safe privileged procedures. The coordinated migration must
add those database protections and narrow actual authenticated role grants. A generic
runtime role must have no direct authority table DML or private/global scans.

The deferred audit FK allows a terminal projection and its mandatory audit append in the
same transaction; a missing audit reference fails commit. It does not prove the audit's
semantic action/actor/target matches the command. The owning guarded command must check
that exact relation and make denial/state/audit/outbox atomic before returning success.
No automatic purge, hard-delete permission or source identity reassignment is introduced.

No migration number is allocated by this document. The DB implementation owner coordinates
protected login mapping/RLS/pools and current Alembic head; auth owns these central/session
models and joined authority semantics. Do not import the unapproved accounting0084–0087
stack merely to obtain0088. Preserve bdf expense/fc principal-connection checkpoints and
original1411dirty files. Fresh upstream is merged locally before the integration slice;
no protected branch, canonical or fork push is authorized by architecture approval.

SQLite tests verify relational shape and deferred FK failure only. Actual PostgreSQL
role/RLS, concurrent joined business/revoke, postwait clock, savepoint/flush,
unknown commit, real Keycloak/Next.js and complete hosted recovery remain required. These
models are not discovered, installed or used by routes; no production readiness is claimed.

## Database transition guards and current evidence

`db/central_security.py` returns fixed-schema migration DDL; importing it installs nothing.
Six security-invoker UPDATE/DELETE triggers and six statement-level TRUNCATE guards pin
search_path to pg_catalog and revoke PUBLIC function EXECUTE. They refuse identifier or
issuer/subject/principal/session/request rebinds, epoch rollback/jumps, missing new audit
references for security transitions, terminal family/identity reopening, altered operation
results, shortened retention and deleted/truncated evidence. Diagnostics use fixed SQLSTATE
SBSEC without row payloads. Mutable ORM revisions are separate from security epochs.

The final owned PG16.15 fixture executed 31 cases with zero skips/errors: actual restricted
LOGIN (no superuser/BYPASSRLS/CREATEROLE/CREATEDB), raw fixture mutation refusal despite
deliberately granted probe DML, valid audited disable/re-enable with distinct epochs,
audited retirement then reopen refusal, metadata-only revision without invented revoke,
terminal journal/family protection, trigger function metadata/privileges and an observed
SHARE-holder/revoke-UPDATE PostgreSQL lock wait. The probe's broad fixture grants are
adversarial test scaffolding, NOT proposed production runtime privileges.

The fixture uses minimal audit/User/Tenant parents, not a complete canonical migration or
audited event payload. This proves those constraints/triggers and one guard-lock mechanism,
not complete authority writer participation, tenant RLS, operator proof, same-command
business commit, or semantic action/actor/target matching of each audit. A real schema owner
can alter triggers; it is trusted maintenance authority, not claimed contained by these
guards. Actual narrowly privileged command owners and no raw runtime DML remain mandatory.

The subsequent current-source fixture executed 38 cases in 1.68 seconds with zero
skips/errors/failures. This includes five mixed central-identity refusals, exact-identity
admission and retained captured epoch1 while the principal commits DISABLED at epoch2.
The admission's FK validity is retained history, not authorization; a live guarded command
must reject that stale captured epoch. The exact fixture TRUNCATE closure includes the
admission table so tests reach the transition trigger rather than an earlier FK refusal.
The separate focused unit selection passes 242 tests. Canonical migration upgrade,
metadata/rollback and actual joined command/current-authority enforcement remain unproved.

The 38-case run used cached PG16.15, 384MiB RAM with equal memory-swap, one CPU and no
network. Minimum sampled host availability was 3505.5703125MiB, above the 3072MiB pressure
guard; owned child cleanup and container absence were verified. This is a bounded fixture
result, not application capacity, full make check, production-role or deployment acceptance.

Failed harness attempts are retained: private-only socket configuration broke entrypoint
before cases; a later all-skipped Compose preflight was explicitly recorded NOT_PASSED,
then fixed with the module's explicit disposable-PG preflight. Final success requires
exact JUnit executed counts, not merely exit0. All owned containers, scratch databases,
roles and private socket paths were cleaned; no application database or service changed.

## Adopted central identity guard

`identity/repositories/central.py` adopts the credential-verified PostgreSQL root
transaction and requires an already-held credential assertion plus a pre-acquired external
recovery permit. It obtains issuer, principal, issuer-qualified identity and family SHARE
locks in a fixed order, refreshes ORM rows and checks the clock/permit after every wait.
It refuses disabled/retired/revoked identities and changed principal/family captures.
It starts or commits no transaction. Close invalidates the handle, not the actual locks.

This is only the central R0 subguard. It deliberately does not implement the complete
session-reader authority interface and cannot return business ALLOW. Tenant/project/current
grant/tenant-binding locks, captured grant and recovery comparisons, session mutation,
joined audit/outbox/business writes, all-writer participation and rollback/commit recovery
remain required before enabling callers. The credential assertion must not acquire locks
or perform remote I/O. Thirty-three synthetic Session/query tests cover ordering, refreshed
SHARE SQL, stale state, missing rows, expiry/regression after each wait and root invalidation;
they do not prove actual PostgreSQL guard contention or production command privileges.

## Customer authority composition

The disabled `identity/repositories/customer_authority.py` layer composes the exact central
handle/root/context/capture with R2 Tenant, optional R3 Project and R4 User, tenant-principal
binding, customer security epoch and optional FDE project membership SHARE locks. All
reads refresh current rows and recheck the parent fence after waiting. Tenant-owned reads
use scoped repositories; central binding reads explicitly constrain tenant, actor and
principal. Tenant/project and user must be ACTIVE, the external subject must match, and
both verified token roles and current database roles must grant the requested customer
role. An operator token alone cannot enter this adapter. Multiple effective customer roles
retain the stricter policies; User.row_version never substitutes for a security epoch.

The locked session reader now also requires the guard to match the admission's exact
principal/issuer/family and captured epochs/binding revision before reading its lease.
A retained older admission cannot borrow a newer identity guard. A missing row is denied,
never enrolled. The current policy input is transaction-local, not a later business token.

Synthetic focused regression is 323 passing tests, including 43 customer authority cases,
37 central subguard cases and 32 reader cases. Actual PG joined-guard/writer barriers,
security-epoch updates for every grant writer, production EXECUTE/DML privileges, durable
terminal-denial journaling, canonical migration and request wiring are still unimplemented
or unaccepted. No enabled authentication behavior is claimed by these disabled modules.

Until tenant/principal uniqueness has been adjudicated, the customer guard reads at most
two retained bindings ordered by user ID and requires exactly one binding for the verified
actor. A duplicate ACTIVE, PENDING or RETIRED binding refuses access rather than selecting
the actor's row and hiding ambiguity. Participating binding writers must take the Tenant
parent guard before inserts; the bounded row lookup alone cannot prevent phantoms from
uncoordinated writers. Four added synthetic regressions bring focused coverage to 327 tests.

## One-use guarded lease and journal writes

`identity/repositories/session_mutations.py` requires the original snapshot actually loaded
by the exact guarded reader/root. It conditionally updates the same scoped lease at its
expected revision and inserts a scoped operation journal; a revision conflict prevents the
journal insert. Bindings, enrollment/recovery generations and authentication anchors cannot
change through this path. Caps only tighten, last activity cannot move backward or beyond
observation, and a new activity timestamp cannot revive an already-expired original lease.
Result fields must match the changed snapshot, retain the operation through the original
absolute horizon and use exact integer-second caps rather than silent rounding.

The writer starts/commits/rolls back no transaction and returns no authorization result.
It is one-use even after SQL/flush/postwait failure; the owning command must rollback all
staged work on any exception. Journal result `committed=YES` is an input describing the
intended final journal, NOT commit acknowledgement; neither the staged result nor an
isolated Coordinator ALLOW may authorize a later business transaction. The actual command
must retain these guards with business/audit/outbox writes and check its final authority,
recovery permit and deadline before commit. Deferred constraints can still fail at commit.

This primitive deliberately is not a drop-in Transaction implementation for the isolated
Coordinator: it does not repeatedly rewrite a logical revision across speculative flushes.
Its 22 synthetic tests plus the three new loaded-snapshot proof cases bring the focused
selection to 352 passing tests. Real PostgreSQL atomicity, duplicate-operation races,
unknown commit reconciliation, current production DML restrictions, audit/outbox and joined
business/savepoint orchestration remain required; no runtime route is enabled.

The one-use mutation path now has eight actual PG16.15 cases (1.23s, zero skips/errors):
lease/journal commit together; owner rollback removes both; guard rejection after the UPDATE
or final flush is rolled back; a duplicate journal aborts the lease UPDATE; a stale revision
prevents insertion; old-root handles refuse writes; committed history decodes as nonauthorizing
REPLAY. These execute the real reader and mutation classes with a deliberately synthetic
authority checker and minimal parents. They do not prove production grants, fixed-login
broker/TLS, joined business/audit/outbox behavior, actual revoke-vs-command barriers or a
canonical migration. The owned 384MiB/equal-swap, one-CPU, network-none fixture and its child
were removed; minimum sampled available host memory was 4506.578125MiB. Full check not run.

## Joined command ownership and savepoint closure

`identity/joined_commands.py` transfers commit/rollback ownership of ONE already-open,
credential-verified and guarded root to a one-use command executor. External recovery
admission precedes SQL; this does not obtain credentials or start a separate root. The
reader locks admission/lease before the trusted SQL-only business callback. Domain audit
and outbox belong in that callback's savepoint; a required security-audit callback records
the final decision. Callbacks must not commit, change root/context/authority, acquire
lower-ranked locks, perform external I/O or return lazy ORM objects. Production privileges
must enforce this trust boundary. A command receipt is never a grant for another transaction.

Replay identity combines a versioned hash of the auth request and a REQUIRED canonical
business-command digest. The trusted caller constructs it from validated action, revision
and canonical payload; an arbitrary browser digest is insufficient. Matching history
returns nonauthorizing REPLAY without repeating business; a changed command digest
conflicts. Unknown enrollment denies without enrollment or a claimed committed journal.

Idle/absolute expiry during business rolls back its savepoint and commits only the
security denial/audit/journal. Waiting never advances captured human activity. Refusal
after savepoint release or security flush rolls back the entire root. Commit errors report
UNKNOWN without retry. Acknowledged commit followed by expiry withholds the value; reconcile
the operation rather than repeat it. Rollback failure retains explicit cleanup uncertainty,
including executor reuse. Credential-context close remains its owner's responsibility.

25 new SQLite orchestration cases use real physical root/savepoints with fake authority
and mutation ports; the focused selection passes377tests. Actual PG16.15 has12cases
(1.54s, zero skips/errors), including four real executor cases for joined fixture effects,
late-expiry security-only commit, audit-failure rollback and replay. They compose the real
reader/mutation/executor but use synthetic authority and fixture domain/audit/outbox rows,
not production privilege or canonical business integration. The12 include the prior8;
do not add their case counts. Owned child/container cleanup verified; minimum sampled
available host memory4160.37109375MiB, unchanged3072MiB pressure guard.

Before enablement: canonical migration/model registration, fixed-login purpose/EXECUTE/DML
restrictions, global/tenant revoke and every grant writer, actor/intent proof, real audit/
outbox integration, enrollment/challenges, concurrency/unknown-commit recovery and actual
Keycloak/Next.js/SMTP/hosted acceptance remain required. Full make check NOT RUN; no route,
service or deployment is enabled here.
