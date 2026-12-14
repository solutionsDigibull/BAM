# Unified identity implementation and acceptance contract

Date: 2026-12-04. Foundation #1411; runtime rollout incomplete.
Current continuation baseline: `29e1887e` on upstream/dev. Preserved policy corrections from the stopped #1411 task are retained; no production/configuration/data mutation. The OTP source audit below was first recorded at `a13b39fe`; its two inspected source files and client auth.ts are byte-unchanged at this continuation baseline.

## Account lifecycle

| Operation | FDE | Tenant Admin | Internal Super-admin |
|---|---|---|---|
| Create/invite | Current authorized tenant admin invites; no self-registration | Fresh authorized operator/admin with explicit authority, bound approval, independent recipient acceptance | Restricted internal provisioning; explicit live operator grant and fresh strong authentication; independent approval target |
| Activate | Recipient link verifies mailbox; durable operation prepares disabled identity then publishes ACTIVE membership | Same recipient proof plus consumed exact privileged approval; admin factors enrolled before privileged use | Internal-only verified identity and operator grant; no customer-portal activation |
| Login | Keycloak password and mandatory email OTP under current policy; accepted membership and assigned-project checks | Keycloak mandatory email OTP plus TOTP under current policy, current admin grant and matching client | Separate internal client/assurance path; never customer portal; phishing-resistant target |
| Promote | FDE to admin uses existing-subject promotion path, fresh actor authentication and exact approval | Grant expansion has same controls; cannot reuse create adapter to adopt account | Separate internal owner administration; customer admin cannot grant operator role |
| Demote | Remove role/project grant atomically, bump authorization epoch and revoke affected contexts | Same; preserve last-admin safeguards; no stale-token grace | Remove live internal grant, revoke operator sessions and pending approvals |
| Recover | Keycloak recovery with bounded single-use proof; revoke affected sessions, notify owner | MFA reset also requires fresh authorized operator confirmation and target identity proof; no email-only privilege recovery | Independently authorized recovery/break-glass procedure; no public reset escalation |
| Deactivate | Disable membership immediately; deny next request, revoke sessions and reconcile IdP | Same plus last-admin/self-deactivation protections | Withdraw grant immediately and terminate internal sessions |
| Delete | Separate approved retention/anonymization workflow after deactivation | Same with replacement ownership and audit preservation | Independent operator approval and evidence preservation |

Hard deletion is not implemented/authorized by this contract. Never cascade-delete approvals,
provisioning checkpoints, tenant business records or audit evidence. Email is mutable contact
data, not the stable identity key. Account recovery must not authorize a new grant or bypass
mandatory authentication. Admin and internal operator bootstrap exceptions remain rollout gates.

## Stable boundaries without a database rewrite

| Port | Required semantics |
|---|---|
| IdentityDirectory | Verified `(issuer, subject)` resolves stable identity; retain current user IDs/lineage. No adopting unrelated existing accounts. |
| TenantResolver | Validated client/identity maps to active tenant plus current membership. Select only authorized contexts; ambiguous/missing mapping denies; NULL is explicit internal scope only. |
| Authorization | Effective current grants intersect token capabilities and tenant/project/private scope; expose version/epoch. Internal operator uses live allowlist, never token-only role. |
| SessionStore | Load/bind/version-check authoritative lease; conditional touch/revoke; server clock after locks; no raw tokens; unknown session denies once enrolled. |
| ApprovalStore | Canonical immutable operation; actor/session/mailbox/scope binding; attempt charge and consume persist atomically with operation/audit. Same idempotency key with changed fingerprint conflicts. |
| Provisioning | Existing ADR 0050 source/ownership/checkpoint/fence contracts; commit before provider I/O; current-authority rechecks; late effects reconciled. |

These are behavioral ports, not duplicated Pydantic API schemas. Any wire schema belongs in
`server/contracts` in its own reviewed PR. No migrations or topology change here. Future cache
keys include issuer, subject, session, client, tenant and authorization version. Transaction-local
tenant context is set on every transaction and pool reuse; never reuse a SQL session across tenants.

Session enrollment is atomic and unique for the IdP identity/session and authorized application
context. A cookie reset or a new app lease ID must still find prior idle/revoked state and its
tombstone. Never upsert existing activity/revocation back to initial values. An expired/revoked
lease can be replaced only through a nonce-bound full active-authentication transaction with
signed auth_time advanced beyond the prior event and no earlier than the integer-second floor of its nonce-bound server challenge. Exact proof expiry is never rounded or extended; the adapter still verifies the active ceremony, nonce, accepted signed precision and one-use proof.
Consume that transaction once. The pure replacement gate checks timing/binding only, not proof.
In-session step-up updates a separately verified `step_up_at`; it never changes the immutable
initial authentication/absolute anchor. Full reauthentication intentionally creates a new lease.
`keycloak_sid` identifies the IdP session; `lease_id` identifies the app lease. Approval continues
binding its actor session to the Keycloak sid; the command also checks the active app lease.
The grant version is a context epoch covering tenant membership and project-grant changes;
operators require a separately live-checked operator epoch. Customer contexts require a nonblank
tenant and matching client; NULL is never admitted solely by supplying limits.

Persist Decision.effective_limits cumulatively even for allowed background requests. Lock state,
load current authority after waits, sample the clock, and commit tightening/terminal expiry/touch
before translating a domain refusal into HTTP; an exception rollback must not erase it. The merged [session transaction matrix](session-transaction-matrix.md) governs the per-path locking review; no global lock rank is approved by this foundation. Include implicit autoflush/FK/trigger acquisition and the actual ADR0050 tenant-first paths before integrating an adapter. Epoch changes must share this
serialization or fail conditional publication. Configured token limits do not shorten existing
signed token exp: API lease checks must deny immediately regardless of remaining token lifetime.

For placement simulation, use synthetic identities and isolated temporary PostgreSQL databases
only. Exercise shared tables+RLS, schema-per-tenant, database-per-tenant in a shared cluster and a
mock placement registry against identical authorization/restore/transaction tests. Compare pool,
migration and operational costs under equal resources. A separate database in one cluster does
not by itself provide independent PITR or customer encryption keys. No new production database
selection follows from toy benchmark timing.

## OTP and approval source audit

Inspected `compose/keycloak/email-otp/src/bullm/EmailOtp.java` and
`identity/approval_otp.py` at the baseline, not runtime secret values.

| Property | Login email code | Exact account approval |
|---|---|---|
| Generator | Java SecureRandom, six decimal digits | Python secrets.randbelow, six decimal digits |
| Digest | HMAC-SHA256; 32-byte runtime key file; constant-time comparison | HMAC-SHA256; separate 32-byte key supplied by caller; constant-time comparison |
| Binding | Realm, authentication parent session/tab, user ID, current email, challenge and code | Versioned canonical array: intent, actor, session, initiating verified email, purpose, tenant, target email/subject/role, sorted projects, exact expiry and code |
| Storage | Digest/challenge/deadline in authentication notes; rate/attempt/consumption slots through SingleUseObjectProvider | Digest and decision persisted by repository/transactional caller; primitive itself does no I/O |
| Expiry | Five minutes; server clock | Five minutes; timezone-aware clock |
| Attempts/resend | Three slots per authentication session, 15-minute TTL; 60-second resend and five recipient sends per 15 minutes | Three failed attempts lock intent; resend/delivery budgets belong to service integration, not primitive |
| Replay | Atomic putIfAbsent consumption marker; previous challenge invalidated on resend | CONSUMED retries accepted=False; row locking and atomic operation publication required |

Login digest does not explicitly encode client, tenant, role, purpose version or expiry; it relies
on authentication-session scoping and later authorization. Audit those invariants in the pinned
Keycloak before altering encoding. The email code is not privileged-operation approval. Recipient
verification never approves an operator request. Neither source inspection nor fake atomic stores
prove real multi-node races, durable cluster restart behavior, mailbox compromise resilience or
correct realm attachment. Inspect grant/reset/direct-flow bypasses, malformed/missing notes,
resend-vs-consume races and account/role/email changes mid-challenge with real Keycloak.

Retain the existing high-entropy recipient invitation token. Hash-only long-term invitation
storage and transient outbox contents/cleanup are distinct. SMTP is at-least-once; response loss
can duplicate a message but must never authorize twice. Approval failure counters must commit
even when the API refuses the request; raising through a rollback dependency must not erase them.

## Factor and recovery comparison

| Method | Meaning and limitation | Direction |
|---|---|---|
| Email invitation/link | Mailbox control; compromised mailbox can redeem it | Keep independent recipient proof; no assurance-level claim |
| Email login OTP | Existing mandatory step; phishable and not approved NIST out-of-band authentication | Preserve until verified migration; do not count as phishing resistance |
| TOTP | Possession factor with shared secret; manual code remains phishable | Keep admin requirement; verify replay/rate limiting and protected recovery |
| WebAuthn/passkey | Origin/RP-bound cryptographic proof; user verification and credential policy determine assurance | Preferred privileged direction; test RP IDs, user verification, enrollment and recovery |
| Device-bound hardware key | Can provide phishing-resistant authentication with user verification; attestation/nonexportability depends on actual device/policy | Preferred operator option; enroll spare independent key; verify actual assurance rather than brand |
| Recovery code/helpdesk | Can become the weakest bypass; independent proof, one-use consumption, notifications and session revocation needed | No mailbox-only admin reset or silent downgrade; bootstrap/break-glass separately audited |

Reference standards: [NIST authenticators](https://pages.nist.gov/800-63-4/sp800-63b/authenticators/),
[session management](https://pages.nist.gov/800-63-4/sp800-63b/session/), and
[Keycloak flows/WebAuthn/session settings](https://www.keycloak.org/docs/latest/server_admin/).
No NIST AAL certification is asserted by this design.

## Session and operation threats

- Poll/refresh/stream traffic sustaining unattended access: separate human-activity deadline from
  cookie/IdP idle; gate API, refresh and UI on the authoritative lease.
- Silent SSO after app expiry: require active authentication using supported Keycloak max_age,
  prompt and assurance flow, then verify returned signed auth_time/context; a successful redirect
  is insufficient. SSO/client maximums must not allow longer effective app access.
- Role promotion/demotion or tenant switch: live grants, exact context binding and epoch change;
  shortest applicable policy; new privilege requires new assurance, not automatic token upgrade.
- Logout race with touch/refresh: conditional row update under shared version/lock; revocation
  wins; remote termination retried after local commit. Tombstones cover refresh uncertainty.
- One tab/device observing another account: no token/draft data in localStorage; private saved
  work is namespaced and access checked; tabs synchronize lock UX without sharing secrets.
- Approval substitution/replay: immutable fingerprint, constant-time digest check, locked consume
  and unique operation/audit in one transaction. Sample clock after tenant-first locks.
- Provider response loss/stale lease: preserve source and checkpoints, reconcile owned identity,
  never enable login from INVITED or ambiguous bindings. FAILED after durable ACTIVE can still
  allow ACTIVE membership; FAILED PREPARED cannot.
- Key/SMTP outage: fail closed for new privileged proofs; preserve accepted durable work for
  retry. Distinct login/approval keys, key versions, protected tmpfs reader scopes, consumer
  recreation and old-proof invalidation/expiry plan are required. Do not print keys to test logs.

## Ordered delivery and acceptance ledger

1. Foundation #1411: lifecycle, policy and threat contract; pure policy test component only.
2. Authoritative session schema/ports (contract PR), PostgreSQL adapter and conditional races;
   current-grant/operator integration. No destructive migration; require reversible version.
3. Couple server session enrollment, API/refresh checks, event revocation and realm settings;
   preserve production behavior until real-Keycloak acceptance proves the complete boundary.
4. Unified `/login`, verified context resolution/chooser, compatibility routes, safe deep links,
   Keycloak dynamic stages/theming; no credential collection in BAM. Scope cookie context across
   tabs explicitly; do not add another provider or relax signIn checks without reviewed contract.
5. Warnings/lock, CSRF-protected intentional Continue, secure reauthentication and private draft
   recovery; two tabs/devices and account switches.
6. Finish #1265/#1267 provisioning/invitation, exact privileged command/recovery consumers and
   internal operator client. Retain all ADR 0048/0050 ownership/authority/recipient invariants.
7. Hosted candidate acceptance, secret cold-boot/rotation/recovery, SMTP outage and production
   performance measurements. Publish commit/image/realm/migration provenance and raw verdicts.

Each stage is a separate small issue/PR with explicit ownership. A component merge does not
enable policy. Pending old tenant/operator PRs must be reconciled with ADR 0050, not blindly merged.

Required real acceptance cases (all pending for this new design):

- Real Keycloak FDE/admin/dual-role/no-role/internal-user browser paths, invitation setup,
  correct MFA, safe callbacks and deep links. Wrong client/tenant/project and unknown sid deny.
- OTP incorrect/expired/replayed/resent/concurrent, email/role/session changes, SMTP response
  loss and restart. Prove only one consume across real parallel provider requests.
- Approval session expiry/logout between intent and confirm, three concurrent wrong codes,
  changed fingerprint/idempotency, independent target proof, current authority lost during RPC.
- PostgreSQL barriers: touch versus revoke, idle/absolute expiry while lock waits, clock sampled
  after lock, session epoch changes on two app replicas, approval charge survives refusal.
- Polling/refresh/stream/heartbeat never moves human idle; Continue cannot revive an expired
  session; absolute deadline unchanged after activity or silent SSO; refresh-token reuse denied.
- Logout/all-device revocation/admin-console logout/disable/demotion/compromised key response;
  no cache grace for privileged operations. Restore retains revocation and operation bindings.
- Recovery and factor replacement cannot bypass stronger factors, grant permission or reveal
  private drafts. Frozen/immutable business data remains protected after reauthentication.
- OpenBao absent/incomplete/rotated/restarted, consumer old inode, SMTP unavailable/dead letter,
  worker retry and cold boot. No readiness from isolated checker metadata alone.
- Production-mode browser/server measurements on pinned Node/Keycloak: cold/warm login and
  refresh p50/p95, sample size, context lookup/request latency, bundle/compile timing, CPU/RSS;
  separate dev HMR costs. Redact callback codes/cookies/headers from traces.

Existing report evidence is timestamped and incomplete: baseline includes merged provisioning
login gate and profile protection; earlier hosted failure skipped Keycloak/stack E2E. No public
HTTP200, closed issue, SQLite test or provider fake constitutes acceptance of these journeys.

## Local continuation and dependent contract

The merged [session persistence contract](session-persistence-contract.md) adds precision-aware
challenge comparison, admission-wide generations/tombstones, committed denial/tightening,
external recovery high-water and live authority prerequisites. They are adapter obligations,
not implemented storage or enforcement in this four-file foundation. `Binding` validates only
internal primitive shape; it cannot authorize a tenant or internal operator. The pure policy
uses zero future-time grace; no issuer skew tolerance is silently granted. A verified full
authentication in the same signed second as the previous event is insufficient for replacement.

ADR0053 avoids the existing Cube ADR0052 reservation. Original dirty #1411 files remain
untouched in their preserved worktree. Full local checks, real browser/Keycloak, PostgreSQL
concurrency, shared API/refresh/UI enrollment and runtime rollout have not been accepted.
