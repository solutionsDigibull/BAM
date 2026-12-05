# Central identity authority storage

Local implementation follows the approved final ADR76a07c91. Six central definitions in
`identity/central_models.py` extend the auth-owned storage contract. This schema-integration
branch registers them for metadata discovery and adds local revision0085; no live migration
or runtime authentication enforcement is enabled. Existing Users, roles, memberships, approval IdP sid and all stored IDs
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
SQLite shape tests do not install these links in PostgreSQL; the local0085 migration
now supplies the additive schema, separately tested below.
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

LOCAL revision0085_customer_session_authority follows the DB-owned0084_project_tenant_root;
this is not an upstream reservation and numbering must be rechecked before publication. The DB implementation owner coordinates
protected login mapping/RLS/pools and current Alembic head; auth owns these central/session
models and joined authority semantics. Do not import the unapproved accounting0084–0087
stack merely to obtain0088. Preserve bdf expense/fc principal-connection checkpoints and
original1411dirty files. Fresh upstream is merged locally before the integration slice;
no protected branch, canonical or fork push is authorized by architecture approval.

SQLite tests verify relational shape and deferred FK failure only. Actual PostgreSQL
role/RLS, concurrent joined business/revoke, postwait clock, savepoint/flush,
unknown commit, real Keycloak/Next.js and complete hosted recovery remain required. These
models are locally discoverable with the additive revision, but are not installed live or
used by routes; no production readiness is claimed.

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
That earlier focused selection passed242tests. Current schema upgrade/drift and rollback
refusal evidence is recorded below; actual production current-authority enforcement remains
unproved. Earlier fixture results do not replace canonical integration tests.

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


## Local additive schema integration

The separate schema branch merges exact reviewed DB4a7cda2e (including0084 and postwait
credential fixes), then adds frozen self-contained0085_customer_session_authority and
identity model discovery. All11 new auth tables start EMPTY; existing tenant/User UUIDs,
external subjects and lifecycle remain unchanged. There is no implicit enrollment, seed,
backfill, purpose LOGIN issuance, routine grant, route or authentication activation.

Upgrade refuses pre-existing target objects or unexpected default table/helper grants.
New-table PUBLIC rights are revoked; this does not contain the actual owner/superuser or
certify that a deployed app has a separate maintenance role. Parent table locks use NOWAIT
and bounded settings. The central transition SQL is frozen into the revision rather than
importing changing application models during historical migration. Downgrade refuses ANY
row in the new authority tables before removing anything; it never deletes security history
or uses CASCADE. Used databases require an explicitly reviewed forward recovery/migration.

Five actual PG16.15 cases passed4.37s: full canonical baseline upgrade to0085, one head,
71 application tables in the scratch DB, Alembic metadata check and empty downgrade/upgrade;
legacy IDs/subject/state preserved with zero new principals/admissions; retained evidence
refuses downgrade atomically; pre-existing target refusal; busy parent refusal; and unsafe
default-grant refusal. These are5testcases, not a claim of5production acceptance areas.
The fixture lacks the deployed sbam_app role; production privilege/cutover proof remains
separate. The first generated revision used integer0 boolean defaults and failed3cases
(2refusal cases passed); those logs are retained. Correct SQLfalse defaults passed the
corrected run, followed by this final legacy-preservation run. No failed/earlier coverage
is added to final counts. All owned runtimes were removed; minimum available4416.171875MiB.

D05 contract reservations: `bam.auth.joined_customer_command.v1` for COMMAND and
`bam.auth.private_object_gateway.v1` for PRIVATE. The current approved SQL routine grant
list is EMPTY: the Python executor is not a PostgreSQL callable and these strings prove
neither actor identity nor installed enforcement. Future exact routine signature/owner/
source and actor/intent/live-guard proof need review. Users/project_members/revoked_sessions/
account_approvals stay security authority with no generic exposure. Approval.session_id
continues to mean IdP sid, not an app lease. Legacy unqualified revoked sid must not be
silently treated as the new issuer-qualified family identifier.

381focused auth tests pass after discovery integration; a separate88-case identity/project
API and metadata compatibility selection passes22.38s (includes5DB-rootunit cases already
represented in DB-owner evidence, not additive architecture coverage). fullmakecheck, actual production
RLS/role enrollment, every authority writer, real business adapters and Next/KC/SMTP/hosted
recovery remain unaccepted. Production migration, destructive cleanup and deployment are
not authorized by these local schema tests.

## Root commit ownership hardening

The executor now installs a temporary Session.before_commit guard for its one command.
Ordinary repository `Session.commit()` calls in business/audit callbacks refuse before
publication; only the executor's final root commit is permitted. Nested savepoint release
remains allowed. The exact underlying Connection/root is also pinned, so a low-level root
replacement reports UNKNOWN rather than an incorrect NO/success. Low-level Connection/
DBAPI control remains explicitly outside the trusted callback contract; Python callbacks
are not a sandbox or a replacement for narrowly owned SQL routines and privileges.

Listener setup/removal failures withhold results and retain cleanup uncertainty; the
listener is removed on normal completion and cancellation. Cancellation rolls back while
preserving the initiating exception. 31executor unit cases now cover these boundaries;
387focused tests pass4.00s. Actual PG13cases pass1.52s, including normal callback commit
refusal with zero published business/security changes. Those13include the earlier12,
not additional coverage. All owned resources removed; minimum sampled available4213.94921875MiB.
Schema5-case proof remains separate and unchanged. No live request/enrollment is enabled.

## First-login staging checkpoint

`identity/enrollment.py` supplies an INTERNAL trusted-verifier result, not an HTTP/token
verifier. Its adapter must first validate signature, configured issuer/audience/client,
PKCE/nonce and active ceremony outside SQL. Proof binds resolved local actor/tenant,
subject/sid/client, server lease/proof IDs, nonce digest and signed integer-second auth_time.
It uses the reviewed floor(challenge) precision rule, <=60s verifier-result window, and
existing require_assurance policy (verified mailbox, known ACR, max_age300; ADMIN2/FDE1).
The held customer guard requires that exact CurrentUser identity/roles and external recovery
permit. These are not obtained from a GUC or restored SQL generation.

`identity/repositories/enrollment.py` stages admission, lease, consumed marker, operation
journal and fixed-shape security audit in the SAME already-guarded root, ordered admission
->lease->challenge->journal->audit. It uses tenant repositories and exact central captures.
Unique-admission waits end in a fresh proof/clock check and retained-state reread. No upsert
resets history. Revoked/old-generation or new proof/lease/nonce cannot silently create a
replacement; only exact unexpired replay with matching audit returns without activity touch.
Intentional replacement still needs its separate challenge/generation protocol.

No commit, cookie, initial principal/family provisioning, provider call or route is installed.
STAGED is not commit acknowledgement. The service owner must retain guards, audit and final
fence/deadline through commit before browser success; failure requires whole-owner rollback.
This must eventually run behind the reviewed purpose-specific command boundary, with no
raw generic DML grant. Creating this Python type is not actor-proof or SQL-routine approval.

39new enrollment unit cases, two recovery-composition and six verified-user guard cases
bring focused local coverage to434passed4.59s (mocked SQL/verifier, not JWT/Keycloak proof).
The seven actualPG enrollment cases were initially prepared and held until DB's shared
window cleanup handoff. Their subsequent execution is recorded below. Earlier13joined/5migration/38central cases
are separate and do not prove this new path. Fullmakecheck, route/refresh/logout, operator
and replacement/step-up enrollment, every authority writer, private-object gateway, real
supporting-service acceptance and hosting coldboot/rotation/recovery remain unfinished.

Enrollment proof additionally requires the verified signed source credential's expiry and
cannot have valid_until beyond that expiry. The verifier must extract this from verified
claims, not browser input or an unverified decode. Roles and source expiry are included in
the versioned proof fingerprint so changed capability evidence cannot replay as the same
proof. 41enrollment unit cases originally passed; the later enrollment PG and replay-read
correction below supersede the earlier runtime-pending state. No JWT parsing or source-expiry default is added.


## First enrollment PostgreSQL proof and replay privileges

The first owned run passed4/failed3: exact replay attempted FOR UPDATE on a consumed-proof
marker while the probe deliberately had SELECT/INSERT but no UPDATE. Complete failure
records were retained. The implementation now keeps its admission/lease UPDATE guards but
reads already-consumed marker and append-only journal evidence without a new row lock.
Participating challenge writers must acquire that same admission parent first; the new
read mode does not establish all-writer participation or immutable privileges by itself.
Fixture grants were NOT widened to make replay pass. Marker mutation/consumption remains
a separate guarded operation, not permitted by this replay path.

Corrected source passes437focused tests4.63s, including42enrollment cases, and all7actual
PG enrollment cases1.32s with zero skips/errors. Cases exercise staged commit of lineage
and actual security audit, exact replay without activity touch, retained revoked/new-ID
refusal, proof expiry after insert with whole-owner rollback, and a previously consumed
nonce refusing publication under another IdP sid. These use the real enrollment/audit
code against ownedPG but synthetic verified-login/current-authority fixtures, not live
JWT/MFA/Keycloak or production purpose-role enforcement. No cookie or route is enabled.
The container/child were removed; minimum sampled available3928.0546875MiB, no low samples.
The earlier4/3attempt is not added to final successful coverage. New full reauthentication,
generation replacement/step-up, global registration and request lifecycle remain unfinished.

## Explicit full reauthentication staging

`repositories/reauthentication.py` adopts the same guarded root as first enrollment.
A trusted ceremony owner supplies `ReplacementTarget` (retained admission and previous
lease UUIDs, exact generation and revision) together with `FullAuthenticationProof`.
These internal values are not accepted as an unauthenticated HTTP request or verified
merely because their dataclasses construct successfully. Signature, active login,
PKCE/nonce, issuer/audience, assurance and initiating-browser checks remain outside SQL.

The writer locks the retained admission and current-generation leases in UUID order
(maximum64 siblings; larger sets refuse), refreshes after waits, and requires full auth
to advance beyond both the last full login and every sibling's step-up/authentication.
The current central guard must still admit the exact immutable principal/issuer/family;
a revoked global family never reopens here. Current captured epochs may replace stale
captures only after current authority validates the proposed capture. The prior
admission's exact generation/revision is conditionally advanced once, its retention
cannot shrink, and new lease/consumed nonce marker/journal/real security audit are staged
in the same root. Old leases remain untouched; their earlier generation is denied by
the guarded evaluator. No ordinary refresh or cookie rewrite can invoke this behavior.

An exact retry is nonauthorizing replay, with no generation advance or activity touch.
Changed proof IDs, nonces, target revisions or lease identities cannot replay the prior
ceremony. A reused nonce or expiry after the update requires the owner to roll back the
WHOLE root, including the generation change. The returned staging receipt is neither
commit acknowledgement nor permission to issue a cookie. Every participating lease,
challenge and generation writer must acquire the admission guard first; that all-writer
protocol and final commit fencing remain activation requirements.

The combined first-enrollment/replacement fixture passed14 actual PostgreSQL cases
(zero skipped/errors), using synthetic verified proof/current authority and fixture
privileges. Cases include siblings retaining generation1 while the replacement uses2,
exact replay, stale revision/step-up/nonce/proof refusal, stored-clock regression and post-update
expiry rollback.
This is not real Keycloak, production purpose ACL, browser callback or activation proof.
Ordinary step-up, central registration, request/refresh/logout integration, external
recovery custody and real browser/IdP acceptance remain unfinished.

## Ordinary MFA step-up staging (disabled)

`repositories/step_up.py` provides `GuardedStepUp(...).stage(StepUpTarget,
retain_until=...)`. The caller supplies the same trusted FullAuthenticationProof and
held current-authority/recovery ports used for enrollment. This path additionally
requires ACR2 and exact retained admission/generation/revision/lease identity and lease
revision. It is not a `mark_step_up(sid)` setter, a token verifier, or an enabled route.

The transaction acquires admission then lease, refuses revocation, stale generation,
recovery changes, regressed clocks and already expired idle/absolute limits, and checks
fresh assurance after blocking reads. Signed authentication time must strictly advance
previous assurance. The lease's original authentication anchor, activity timestamp and
admission generation stay unchanged; policy caps can only tighten. Step-up does not
renew idle time or absolute lifetime. The one-use nonce marker, conditional assurance
update, exact operation journal and security audit share the same root. Exact retries
are nonauthorizing replay; changed ceremony, target or journal identity refuses. The
owner must roll back every staged write on SQL/proof/fence failure and perform final
commit fencing. A staging receipt does not acknowledge a commit or issue a cookie.

Focused mocked-SQL tests cover one-time step-up/replay, unchanged lifetime/generation,
ACR1 refusal, revoked/stale generation/revision/recovery/clock/nonadvancing proof and
cumulative policy tightening. Six additional owned PostgreSQL cases are prepared but
NOT RUN in this checkpoint: positive/replay anchor preservation, insufficient assurance,
reused nonce rollback, idle expiry, superseded generation and post-update proof expiry.
Existing enrollment/reauthentication PG evidence predates this new module and is not
credit for its behavior. No runtime activation, SQL routine grant or reconciliation with
an alternate `user_sessions` authority is implied.

## Authentication staging commit owner (disabled)

`identity/authentication_commit.py` adopts one already-active verified PostgreSQL root
and its exact Connection transaction. `AuthenticationCommitOwner.execute(stage)` accepts
only a trusted SQL-only staging callback using that same Session, proof, current authority
and independent recovery permit. The callback must perform the existing guarded enrollment,
full reauthentication or step-up logic; this wrapper is not a token verifier, enrolment
shortcut, HTTP route or business authorization. It does not start a new root or issue a cookie.

The owner refuses dirty input, mismatched receipts or a changed root, intercepts normal
callback Session.commit attempts, flushes before checking proof/authority/expiry, and repeats
that fence in its own commit listener after earlier class callbacks. It returns separate
NO/UNKNOWN/YES commit acknowledgement. A thrown commit acknowledgement is UNKNOWN even if
the database committed; retry must reconcile the exact journal in a fresh guarded root.
There is no automatic restaging. Post-commit proof/permit/lease expiry withholds publication,
while retaining the known commit result. Retained replay rolls back its read root and never
produces a fresh publication receipt. Cancellation preserves the initiating exception and
attempts rollback. Rollback/listener cleanup uncertainty suppresses the staged result.

`receipt.published` means only acknowledged, still-fresh STAGED completion of this trusted
path. It is not a reusable business capability. The browser callback owner must still bind
its initiating browser/nonce, perform the selected authority cutover and issue transport
only after that exact result. No arbitrary Python/driver containment is claimed: low-level
transaction replacement is detected as uncertain ownership, not sandboxed; no process can
make a network commit acknowledgement atomic with a browser response. The caller retains
responsibility for verified connection cleanup and unknown-outcome reconciliation.

Qualification at this checkpoint:17 additional mocked Session/Connection/event fault tests
pass. Four real PostgreSQL composition cases are prepared (fresh commit, premature callback
commit refusal, actual commit with lost acknowledgement, final-flush expiry rollback) but
NOT RUN while the shared runtime is active. Step-up PostgreSQL cases are likewise pending.
No previous PostgreSQL result is credit for this new owner or its callback integration.


## Coordinated actual PostgreSQL publication qualification

The frozen local e24c441c source now passes all24 enrollment, full-reauthentication,
ordinary MFA step-up and commit-owner PostgreSQL cases (3.40s, zero fail/error/skip).
This supersedes the pending-PG labels in the preceding milestone notes for these ten
new cases; earlier test counts remain historical and are not added to24. In particular,
the six step-up cases prove unchanged lifetime/generation, one-time proof/replay,
insufficient assurance/reused nonce/expired idle/superseded generation refusal and
post-update proof expiry rollback. Four owner cases exercise actual commit acknowledgement,
premature callback commit refusal, a real commit followed by lost acknowledgement reported
UNKNOWN without retry, and final-flush expiry rolling back all evidence.

Evidence is retained outside the repository in
`/home/Fool/bam-hosting-lab/auth-publication-pg-20261205-082704/` with exact source hashes,
JUnit results, resource ledger and cleanup identity. The fixture used cached PostgreSQL16.15,
384MiB RAM=swap,1CPU,networknone, its own private Unix socket and tmpfs data, with the
unchanged3072MiB three-sample guard. Concurrent Claude fixture ownership was explicitly
coordinated; no other task's socket or database was used. The exact owned container was
removed and test process reaped. No service/host change, real credential, live schema,
HTTP route, cookie issuance, real Keycloak proof, production SQL grant or all-writer
activation is accepted by this fixture. Full make check remains not run.

## Single-authority HTTP integration ports (disabled)

`identity/request_adapters.py` is the auth-owned adapter boundary; HTTP/core/pool wiring
remains owned by the integrating task. `prepare_customer_session(session, *, user,
context, binding, capture, tenant_binding_revision, required_role, permit,
assert_execution_boundary_held, assert_credential_held, clock)` adopts an already-active
verified root. The Session may come from a pool: it need not originate from the
`PrincipalSessions.open` class, but must satisfy the identical actual-root guarantees.
The factory never begins, commits or switches connection, role or tenant. It constructs
central R0, customer R2-R4 and the scoped admission/lease reader in that order after C0.

Caller inputs are INTERNAL trusted values. Resolve the immutable issuer/principal/family,
local actor, reviewed current epoch/binding version and app lease UUID through the
server-owned identity/transport context. A bearer sid is not an app lease identifier;
unknown ordinary access must not generate a new UUID and enroll it. Issuer URI comes
from the verifier's accepted issuer, never a request field. Neither a tenant SQL LOGIN,
a route/project UUID, a mutable Session.info value nor a contract-label string proves
human authorization. Missing central identity/family/enrollment remains a refusal until
the separately verified registration/active-callback path exists.

The two required assertions are independent fail-closed infrastructure ports:

- `assert_execution_boundary_held(session, context)` must reject unless the actual
  execution role/approved SQL boundary permits the selected guarded command. Tenant
  COMMAND purpose is insufficient for raw global/critical ORM tables. This callback
  does not create or approve a definer routine, and no production no-op is supplied.
- `assert_credential_held(session, context)` must attest the already-held C0 mapping
  guard for the same Session, physical Connection and current root: authenticated
  session_user/OID, tenant, database, credential generation and purpose. Verify the
  protected mapping/current role flags and post-wait lifetime BEFORE handing out the
  root; maintain a root-bound internal receipt and revalidate at each new root. The
  assertion itself must not perform provider I/O, change roles or acquire C0 below R0.
  A pool's dictionary bookkeeping alone is not that receipt. Warm checkout and
  savepoint release must not silently replace the root or loosen the credential scope.

The returned one-use `CustomerSessionPorts` exposes:

- `admit(request, *, retain_until, audit)` for an ordinary security-only request check.
  It delegates to the joined evaluator with no business callback. Unknown leases deny;
  no implicit first-seen bearer enrollment occurs. Even a committed ALLOW cannot be
  reused by a later handler: mutating work must rebuild guards in its own fresh root.
- `command(request, business, *, command_digest, retain_until, audit)` for the actual
  joined business/root commit. The SQL-only callback, its audit/outbox and security
  changes share the same Session/root. Strongest affected authority/finance modes and
  complete source/domain closure must be declared before locks; this helper does not
  add unreviewed multi-actor guards or silently retrofit authority writers.
- `first_login(proof, *, retain_until)`, `reauthenticate(proof, target, *, retain_until)`
  and `step_up(proof, target, *, retain_until)` for a trusted active callback. The exact
  verified user/context/binding must match the prepared ports. These call the existing
  guarded stagers through AuthenticationCommitOwner and return its acknowledgement,
  not HTTP cookies. Fresh nonce/PKCE/initiating-browser and cryptographic verification
  remain prerequisites. A replay is never fresh publication.

Each port consumes the root once; an admission check followed by a business call on the
same ports refuses. A caller owns rollback on preparation/input refusal, and verified
connection cleanup afterward. Unknown commits require journal reconciliation, not retry.
Tenant/project/global revoke, new principal/family registration, the trusted SQL execution
boundary and complete all-writer rollout remain unfinished; do not enable the central
request cutover or grant raw critical DML merely because these Python signatures exist.
The interim `user_sessions` path must be retired in one reviewed cutover, not dual-written.

Seventeen additional focused tests exercise connected ordinary unknown denial, joined
business/audit/journal, one-use request-check isolation, real stager-to-commit-owner wiring
under synthetic authority, binding refusals and execution/C0 checks before any global
query. This is orchestration/SQLite/mock evidence, not PostgreSQL role/HTTP cutover proof.
