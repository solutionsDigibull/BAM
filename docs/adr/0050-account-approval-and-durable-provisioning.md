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
