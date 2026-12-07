# Durable session persistence contract

Status: behavioral contract for #1415 (DB06), part of #1413. No schema, adapter, route,
policy setting or enforcement is enabled. Foundation #1411 and its corrected policy remain
separate work; this document neither imports nor supersedes that unmerged implementation.

Preserve [ADR 0048](../adr/0048-provider-independent-smtp-and-account-provisioning.md) and
[ADR 0050](../adr/0050-account-approval-and-durable-provisioning.md). Keycloak owns credentials,
factors and IdP sessions. BAM owns current business grants, application admission, operation
approval and durable provisioning checkpoints. Tokens, cookies and database records have
separate lifetimes. No database-engine or multi-organization identity rewrite is required.

## Identity and persisted records

Names describe logical records, not approved table names, SQL types or duplicated wire models.
All times are timezone-aware server UTC; IDs are opaque and server-bound. Every mutation uses
an expected revision or equivalent locked comparison. No raw access/refresh tokens, passwords,
OTP values, private keys or recovery material belong in these records or Temporal history.

| Record | Required fields and uniqueness | Invariant |
|---|---|---|
| Admission | admission_id, issuer, subject, keycloak_sid, auth_generation, latest_full_auth_time, terminal state/reason, deny_until, revision | Unique(issuer, subject, sid); issuer-qualified sid lookup for IdP-wide logout. Terminal generations remain discoverable through every accepted token/refresh horizon |
| Application lease | lease_id, admission_id, auth_generation, client_id, scope, grant_epoch, recovery_generation, initial_auth_time, created_at, last_interactive_at, step_up_at/assurance, cumulative caps, terminal state/reason, revision | Separate app identity from IdP sid. Unique current admission-generation/client/scope binding; new cookie or lease ID cannot bypass prior admission lookup |
| Customer scope | tenant_id, current local user ID, optional selected project ID | Tenant and active membership required; selected project requires current assignment/explicit permission. No blank/NULL tenant or browser-provided grant |
| Operator scope | explicit internal context tag, stable operator actor reference, operator epoch | NULL tenant permitted only with current restricted operator authority and correct internal client/assurance. Not a tenant wildcard or token-role-only grant |
| Reauthentication challenge | challenge_id, nonce digest, actor/client/scope, prior admission-generation, started_at, expires_at, consumed_at, revision | Single-use, bounded, bound to full active ceremony; signed returned auth_time must advance beyond prior event and satisfy the precision-aware challenge comparison below |
| Grant epoch | scope identity, monotonic epoch, revision; principal/tenant/project/operator change coverage | Committed with authority change. Lease epoch is an observed binding, never the current grant authority itself |
| Recovery admission | deployment/placement ID, external recovery generation, externally acknowledged revocation/deletion high-water, release state | Latest authority retained outside the restored SQL/Temporal/object snapshot. Restored local epoch alone cannot authorize release |

Cumulative caps represent idle, absolute, token-lifetime and step-up policy ceilings observed by
that lease. The implementation must reuse the reviewed #1411 policy types/semantics rather
than define competing defaults. The absolute anchor is initial verified authentication time;
created_at, token iat, refresh and cookie renewal cannot substitute for it. Compare time after
blocking acquisition and final blocking flush; transaction-start SQL now() is not a post-wait clock.

Retain current tenant-bound users and IDs. A future principal/multi-organization membership
model needs its own reviewed migration; login unification does not silently authorize it.
Server context resolution checks issuer, audience, client, subject, active tenant/membership,
project/private scope and current authority. Host/path/chooser can select only authorized context.

## Behavioral operations

These are adapter-independent input/result contracts, not HTTP endpoints. Verified proof below
means a trusted server verifier's bounded result, never an assertion supplied by the browser.
An adapter must document where verification ends and the transactional reread begins.

| Operation | Trusted inputs | Atomic persistence/result contract |
|---|---|---|
| Enroll | verified issuer/subject/sid/client/full-auth event, resolved scope/current grants, single-use challenge where required, request ID | Find admission/tombstones by external binding before new lease insertion. Same request+binding returns same result; changed binding conflicts. Consume proof and publish one generation/lease; unknown records may enroll only here, never during ordinary access |
| Replace after expiry/revoke | prior admission-generation/revision, nonce-bound fresh full-auth proof, current scope/grants, new lease ID, request ID | Lock/CAS prior admission and challenge. Reject silent SSO, stale proof, consumed challenge or old generation; advance generation once; every sibling lease of the prior admission generation denies, including other clients/contexts. Explicit full reauthentication may intentionally start new absolute lifetime |
| Evaluate / activity | lease binding/revision, live grants+epoch, current policy, recovery generation, server activity classification | Read current authority after waits; decide against both deadlines before touch. Persist cumulative tightening and terminal outcome even for background/refusal; activity updates only permitted, unexpired matching lease. Return committed allow/deny, effective caps, deadline and revision |
| Step-up | active lease/revision, verified new assurance event bound to actor/client/context and challenge, current grants | Update separate step_up_at/assurance only while active; no initial_auth_time, generation or absolute-lifetime reset. Freshness alone grants no permission or exact-operation approval |
| Grant change / context switch | authorized command, exact target scope, expected grant epoch/revision, request ID | Authority mutation and epoch advance commit together; new context must be currently authorized. Tightening cannot be reversed by a later looser role policy; no session-held then Tenant lock acquisition |
| Revoke | exact issuer/sid, lease, scope or principal target as explicitly selected; authorized actor/reason; request ID | Publish terminal/epoch outcome and remote-revocation intent together. Denial horizon extends monotonically. Same request idempotent; no implicit all-device revocation for one-device logout |
| Approval confirm | current actor/grants, initiating IdP sid, active app lease, fresh assurance, exact existing approval snapshot/fingerprint and request ID | Preserve approval.session_id=Keycloak sid. Validate app lease separately; consume approval+unique operation+audit atomically. Wrong-code/expiry refusal charges/terminal state commit; no code in operation input |
| Recovery admission | externally current recovery generation/high-water receipt, reconciled candidate identities and compatibility verdicts, authorized release | Keep target denied until replay/reconciliation and source/effect fencing pass. Invalidate old sessions/challenges by separate domain policy; never recover authority solely from an old SQL epoch |

Result shape: operation/request identity, exact scope/binding, committed outcome (allowed,
denied, replay, conflict or unavailable), stable nonsecret reason code, current revision and,
for lease evaluation, effective caps/expiry. A denial is not a generic exception until required
security mutations commit. Unavailable means no authoritative success may be reported; adapters
must surface uncertain commit and resolve by exact request identity before retrying effects.
Return transport-specific public errors separately, without exposing cross-tenant record existence.

The transaction owns grant rereads, conditional persistence and commit. Repositories flush but do
not commit/provider-call; a service must own the domain-result commit boundary. Existing auth
request-session settlement may roll back an open read transaction: it must not discard required
security writes. If business work later refuses, preserve the committed security result without
accidentally committing refused business mutations. Document this boundary before implementation.

No full operation is claimed atomic across Keycloak, SMTP, Temporal and SQL. Claim/intent commits
before external I/O; provider uncertainty uses exact operation ownership and reconciliation.

## Non-resurrection and authorization

- Ordinary access denies unknown leases once coupled enrollment is activated. Do not enable this
  rule before all accepted entry/refresh/recovery paths enroll through the verified boundary.
- Admission lookup survives cookie deletion, new app IDs and terminal lease cleanup. Never upsert
  last_interactive_at or revoked state to initial values on conflict. Cleanup must not permit replay.
- Same sid may survive real IdP reauthentication: accept generation advancement only after verified
  active ceremony, not sid novelty. A new sid cannot bypass principal disable or current grants.
- Idle and absolute deadlines both apply, with strict expiry at the deadline. Polling, token refresh,
  prefetch, stream/WebSocket heartbeats and workflow execution never extend human idle.
- Intentional commands/Continue require trusted classification, CSRF protection where applicable,
  bounded frequency and current admission. Browser time/foreground reports are hints, not authority.
- In-session step-up cannot extend initial absolute lifetime. Admin step-up at 7h59m must not allow
  an original 8h absolute lease past its deadline; defaults are proposals until coupled rollout.
- Persist min(previous cumulative caps, current applicable policy) on background and refusal too.
  A later demotion/configuration rollback cannot restore a previously discarded longer cap.
- Current grants intersect token capability and scope. Critical commit must serialize with grant
  revocation via reviewed guards or epoch predicates; middleware's earlier read is insufficient.
- Current internal-operator grants/client foundation is pending. Proposed records do not implement
  #1408/#1279/#1270/#1268. Old #1272/#1280 are closed/superseded; their requirements still need current-contract implementation.

## Authentication precision and sibling generations

For the pinned verifier contract, Keycloak signed auth_time uses integer Unix seconds ([token type](https://github.com/keycloak/keycloak/blob/26.8.0/core/src/main/java/org/keycloak/representations/IDToken.java),
[OIDC time definition](https://openid.net/specs/openid-connect-core-1_0.html#IDToken)), while a
server challenge may have fractional precision. Compare auth_time >= floor(challenge.started_at
to Unix seconds), not against the fractional instant; keep nonce binding, active-ceremony proof,
one-use challenge and strict advancement beyond the prior signed full-auth/step-up event. A new
ceremony in the same signed second as that prior event cannot advance generation; require another
verified ceremony rather than inferring freshness from a redirect, new cookie, iat or clock rounding.
Proof expiration uses the exact server deadline; flooring must never lengthen its validity.

The adapter must pin accepted timestamp precision and an explicit bounded issuer/server skew
policy, including future-time rejection and clock regression. No unspecified skew allowance or
blanket freshness grace is permitted. Any approved tolerance must not defeat strict prior-event
advancement, challenge binding, expiry or the immutable absolute anchor; unexplained clock offset
is unavailable/refusal until reconciled. Exact tolerance and real signed-token boundary tests are
required before activation, not silently selected by this documentation.

Replacement advances the whole admission generation: all existing leases sharing its
(issuer, subject, keycloak_sid) old generation deny on their next authoritative check, across
clients and contexts. New authorized contexts enroll against the new generation; no automatic
copy of old grants, idle timestamp or step-up assurance. A separate device/IdP sid has a different
admission and is unaffected unless principal/all-device revocation was explicitly requested.
Selective one-context revocation terminates that lease/context without advancing the admission
generation; it cannot bypass its tombstone through re-enrollment with the same old proof.
This chosen boundary must be tested across tabs/clients; it is not existing runtime behavior.

## Existing approval and provisioning boundary

Changing approval.session_id to an app lease ID would break its immutable IdP-session binding
and canonical digest. Any future stored app-lease reference requires a separate additive field,
versioned canonical contract, compatibility and D3 review; this story does not add one.

Verify approval proof under the intent lock against the exact locked intent/revision, canonical
payload, key generation and current attempt state. Never consume using a precomputed "OTP valid"
boolean from before a lock wait; helper verification, attempt charge and consume stay atomic.

Initiating approval mailbox proof and recipient invitation proof remain independent. Accepted
async work need not keep its original browser session active forever, but must revalidate current
initiating authority at each privileged publication. Confirm-time session freshness is distinct
from durable authorization to continue. Preserve tenant-before-operation, unique source operation,
checkpoint independent of FAILED, lease owner/fence/deadline and operation-bound login guard.
An enabled IdP account grants no login until durable ACTIVE/COMPLETE plus active local membership.
Setup-mail failure after ACTIVE does not undo valid membership. SMTP is at least once.

## SQL roles, reset and recovery prerequisites

| Identity | Required boundary before activation |
|---|---|
| Application/API/worker | Fixed session_user/current_user; no owner/BYPASSRLS or SET ROLE path to privileged roles; DML only for owned responsibilities, no DDL/TRUNCATE. Tenant context remains application-trusted |
| Internal operator | Separate authorized context/role; NULL operator rows not cross-tenant bypass. Live grant access restricted, including TRUNCATE denial; platform audit explicitly scoped |
| Migration/maintenance | Separate narrow credentials and reviewed jobs; not reachable via a same-role bypass GUC or arbitrary request flag |
| Keycloak/Temporal/other vendor pools | Independent role, pool and supported vendor migrations; no application tenant context or BAM SQL join into vendor internals |
| Policy/helper functions | Reviewed owner, EXECUTE/default ACLs, security mode, fixed search_path and qualified objects; no untrusted schema CREATE or accidental privilege inheritance |

RLS must test USING/WITH CHECK, owner/superuser exceptions and actual non-owner privileges.
It guards omitted predicates under trusted app context, not arbitrary SQL in a compromised app.
Pool tests cover commit, rollback/nested rollback, exception/cancellation, disconnect/reconnect,
failover and a fresh transaction after each; no stale tenant/project/private/operator setting.
See [PostgreSQL16 RLS](https://www.postgresql.org/docs/16/ddl-rowsecurity.html).

External recovery generation and revocation/deletion high-water custody/provider is undecided.
It must survive outside the backup being restored and fence old API/workers/Temporal/SMTP copies,
including old binaries without generation checks, before outbound release. Local SQL fencing
cannot stop an old process calling a provider directly. Required nonsecret manifest references:
release/schema IDs, per-domain key-version/delivery-generation compatibility and reconciliation
receipts. Keep custody values outside manifests. Recovering OpenBao Raft does not prove historical
application connection ciphertext keys are available. OTP HMAC rotation does not revoke JWTs.
Pending approval/login challenges and app/IdP sessions need separately verified invalidation.

## Delivery and acceptance

[Transaction matrix](session-transaction-matrix.md) specifies current path evidence and remaining
proof. No global lock ranks are approved. No database per tenant/user or new store is selected.
No live DDL, data purge, mandatory factor change, session rollout or private-draft implementation.

Manual DB06-T01: compare admission lookup, advanced full-auth proof, separate step-up/absolute,
IdP sid/app lease, cumulative caps and committed refusal against preserved #1411 corrections and
ADR0050. DB06-T02: verify matrix source paths and explicit unimplemented adapters. DB06-T03:
check two-file diff/links and preserved worktree hashes. DB06-T04: retain coordinator boundary
review; future shared schema/wire work requires actual owner review, not this document's merge.

Next slices: reviewed #1411 policy integration; executable internal ports; additive schema;
transactional adapter and PG barriers; coupled enrollment/API/refresh/logout; real Keycloak/browser
acceptance and recovery. Keep them separate and dependency-checked. Tests must prove silent
reenrollment denial, touch/revoke races, post-wait expiry, two-device/context revocation, wrong-code
commit, cross-parent isolation and stale-worker recovery. They are pending, not satisfied by docs,
SQLite/default-owner tests, public HTTP200, component merge or mocked benchmark.
