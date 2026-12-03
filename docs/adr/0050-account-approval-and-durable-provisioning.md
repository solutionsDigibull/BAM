# 0050 — Bound account approval and durable identity provisioning

- Status: Accepted
- Date: 2026-12-02
- Related: #1338, #1265, #1328; [ADR 0048](0048-provider-independent-smtp-and-account-provisioning.md), [ADR 0045](0045-keycloak-single-node-no-acr-no-tenant-idps-for-mvp.md).

## Context

The requested identity lifecycle requires privileged approval, mandatory login email OTP,
admin TOTP, live authorization and vault-backed keys. The existing invitation acceptance marks a
local membership active but does not durably record Keycloak verification and setup work. Remote
calls inside the acceptance transaction would lose approved work on outages or hold database locks
while waiting for the identity provider. A valid approval must authorize exactly one immutable
operation, including its tenant and initiating session.

## Decision

1. Keep Keycloak as credential authority. Keep BAM's asynchronous FDE invitation and outbox from
   ADR 0048; accepting the high-entropy link proves the recipient mailbox. Do not make FDEs and
   admins coordinate a five-minute OTP exchange. Public self-registration stays disabled.
2. Privileged creation/promotion requires a five-minute, six-digit approval sent to the initiating
   operator's verified mailbox, authorized against current grants. Super-admin remains an internal
   operations role without portal UI. Approval never marks the target mailbox verified. A new target
   must accept its own asynchronous invitation before the operation leaves AWAITING_ACCEPTANCE;
   existing promotion targets require verified identity/mailbox matching the immutable request.
3. Generate codes with Python `secrets.randbelow(1_000_000)` (Keycloak login uses `SecureRandom`).
   Store an HMAC-SHA256 digest under a separate 32-byte approval key. Sign a versioned canonical
   array containing intent, actor, session, verified approval mailbox, purpose, tenant, target email/subject/role, sorted project
   IDs, precise expiry and code. Use constant-time comparison. Three failed attempts lock the intent,
   never the account; expired/consumed intents cannot authorize another operation.
4. Under a PostgreSQL row lock, revalidate current permissions, consume approval/acceptance and
   insert its unique durable provisioning operation with its audit event. Commit before remote I/O.
   The activity input contains only the operation ID; no OTP or credentials enter Temporal history.
5. Provision in checkpoints: reserve/configure disabled identity, persist the returned subject,
   activate after target acceptance and authorized membership are durable, then deliver credential setup.
   Stable operation ownership markers prevent taking over an unrelated pre-existing account.
   Retries reconcile partial success. SMTP is at-least-once; action tokens remain single-use.
6. Login OTP stays in Keycloak before tokens are minted. Password-reset/setup and direct grants
   must not bypass the required login assurance. APIs enforce signed assurance and current DB grants;
   this extends ADR 0045's earlier decision not to check ACR. Explicit browser flow and backend
   enforcement must land together and be tested with real signed tokens before enabling this policy.
7. Deliver distinct approval/login keys from OpenBao into protected runtime tmpfs, with narrowly
   scoped service readers. No OTP key in an image, browser, repository or persistent env file.
   Startup waits for complete secrets; rotation recreates consumers so bind mounts use new inodes.

## Consequences and rollout

The contract/OTP primitive in #1338 is the foundation, not a complete endpoint or provisioning job.
Database models/migration, API transaction, worker reconciliation, realm/API assurance, frontend and
cold-boot/rotation acceptance follow as separate small reviewed changes. Reuse PostgreSQL and Temporal;
no additional queue or cache service. Keep current behavior until each coupled boundary is verified.

The primitive assumes callers hold the intent row lock and persist its outcome atomically. Delivery
cooldowns, actor/mailbox budgets and live privilege checks belong in that transactional service and
must be tested before exposing intent/confirm routes. A digest primitive alone is not that service.

## Persistent storage boundary

The storage foundation (#1375, part of #1339) keeps immutable request snapshots separate from
mutable approval decisions and provisioning checkpoints. NULL tenant rows belong only to internal
operator scope; tenant repositories must never interpret NULL as a wildcard. Database RLS and
immutable-binding triggers complement repository checks. Scoped claims, fencing and transactional
approval consumption follow in #1339/#1265; creating these tables enables no endpoint or worker.

Scoped storage repositories (#1339) require a trusted tenant context, or an explicit internal
operator context inside the logged platform scope. Operator intents are also actor/session-bound.
Claims use PostgreSQL `FOR UPDATE SKIP LOCKED`; checkpoint/retry writes require the current,
unexpired owner and monotonic lease fence. Repositories flush but never commit or call providers.
Callers commit approval consumption, operation and audit together before remote work.

Keep `checkpoint` independently of terminal `FAILED`: a failed delivery must retain whether the
identity was prepared or activated. The ten-attempt budget applies per checkpoint and resets only
on forward progress; expired exhausted claims are explicitly surfaced for audit/recovery. Migration
0080 refuses legacy FAILED rows whose lost checkpoint needs operator reconciliation rather than
guessing external state. This storage boundary does not enable account endpoints or workers.

0080 also refuses downgrade while FAILED operations retain checkpoint information: dropping that
column would make a later upgrade ambiguous. Reconcile failed operations against authoritative
provider/audit state before either direction; neither migration guesses or silently discards it.

## Provider boundary and reconciliation

The operation-owned provider port (#1380) reserves a disabled, unverified account without roles,
organization invitation or mail. An operation UUID and canonical snapshot digest bind its email,
tenant, organization and requested roles. A create timeout is an uncertain result: the next attempt
looks up the exact email and accepts only the same binding. It never adopts an unrelated account,
follows a create Location header, or compensates by deleting a possibly published identity.

Activation requires the consumer to commit recipient acceptance, persist the prepared subject, and
revalidate its current authority and lease first. The adapter checks the organization's tenant alias,
full user binding, effective portal roles (including composites) and organization memberships,
configures the disabled account, then enables it last with verified email and required credential
actions. The ACTIVE checkpoint must be committed before credential setup mail is requested.
Keycloak's execute-actions email is at-least-once: a lost response can cause another setup message;
this adapter makes no exactly-once delivery claim. Only fixed conflict/unavailable errors cross the
provider boundary. Existing-account promotions need their own authorized path; this create adapter
does not adopt an existing unrelated identity.

Before enabling a consumer, the realm must preserve these three administrative attributes and
prohibit end-user writes: `sbam_provisioning_operation`, `sbam_provisioning_binding`, and
`sbam_provisioning_tenant`. Verify this against the deployed user-profile permissions, the
least-privilege service account and actual Keycloak version. Missing attributes fail closed during
reconciliation. Synthetic HTTP tests prove adapter ordering and fault handling, not deployed
realm permissions or a completed invitation/login rollout. No consumer is wired by this slice.

Provider endpoint reference: [Keycloak 26.8 Admin REST API](https://www.keycloak.org/docs-api/26.8.0/rest-api/index.html).

## Accepted invitation executor

The tenant FDE executor (#1384) advances one exact operation per leased call, committing its claim
and closing the session before provider I/O. It revalidates accepted source binding, active tenant,
current initiating admin and local mirror ownership on each stage. A prepared subject and INVITED
mirror commit together before enablement; ACTIVE membership commits before setup delivery. It
refuses operator/APPROVAL and privileged invitation targets rather than bypassing approval.

If authority is revoked during activation while the claim is still current, the owned local mirror
is deactivated and queued through the existing IdP-sync outbox; the operation retains its failed
checkpoint. Expired/stale leases cannot publish a result. Provider-side fencing is not available:
an expired remote call may still finish, so the coupled #1265 integration MUST deny login for
operation-bound INVITED memberships until the ACTIVE checkpoint is durable, rather than applying
the legacy first-login auto-activation rule. This executor registers no route or worker. Source
acceptance/operation creation, activity discovery, login gating and end-to-end acceptance must land
before enabling it; these component tests alone are not account-creation completion.

## Operation-bound login guard

The users mirror (#1386) looks up invitation creation bindings by verified tenant/subject before
legacy insertion or INVITED autoactivation. A bound subject requires one creation binding with a
durable ACTIVE/COMPLETE checkpoint and an existing ACTIVE local membership; an enabled provider
account or valid signed token alone is insufficient. Missing/ambiguous/incomplete bindings deny
login without creating or activating a mirror. A FAILED operation retains whether activation
completed: setup-delivery failure after ACTIVE does not undo a valid membership, while FAILED
PREPARED grants no access. Local deactivation and tenant mismatch checks remain authoritative.

Legacy subjects without invitation provisioning bindings keep their existing behavior. A partial
tenant/subject index supports this live lookup. The guard is a prerequisite for wiring the FDE
executor, not proof that create/accept/worker flows or privileged approval are enabled. Privileged
CREATE/PROMOTE consumers must enforce their separate approval and grant publication boundaries.

## Tenant invitation transaction lock order

Tenant invitation command and executor publication transactions acquire the tenant row before
an operation row (#1394). The executor repeats this ordering after any rollback, re-reads the
owned fence/state, and samples the clock after blocking tenant and operation acquisition. Source
acceptance and the scoped operation checkpoint are refreshed after tenant acquisition. A cached
pre-wait PENDING/accepted snapshot must not skip a prepared mirror check or authorize a provider
call after revocation. Its
existing final flush/deadline check still controls commit. Provider RPCs occur only after the
claim session closes; no tenant or operation lock crosses a provider call.

The ordered PostgreSQL barrier tests cover a tenant-first caller requesting the same operation,
expiry while waiting for the tenant, a replaced fence, and tenant-lock reacquisition following
an integrity rollback. The old executor ordering produces a PostgreSQL deadlock against that
proposed caller; this is an integration proof, not a claim an enabled production route had
already deadlocked. Future commands must use the same tenant-first protocol. Drain old consumers
before enabling the coupled API/worker rollout so old operation-first transactions cannot mix
with the new order. Internal operator/NULL-tenant approval needs its own explicit actor/scope
locking protocol; a missing tenant is never a wildcard. This slice enables no route or worker.

This follows PostgreSQL16's guidance to acquire locks in a consistent order. Read Committed
uses statement snapshots, so authority/source reads must follow blocking lock acquisition.
References: [explicit locking](https://www.postgresql.org/docs/16/explicit-locking.html),
[transaction isolation](https://www.postgresql.org/docs/16/transaction-iso.html).
