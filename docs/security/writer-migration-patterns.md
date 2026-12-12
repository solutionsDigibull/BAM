# Reusable writer-migration SECURITY CONTRACT (implementation patterns)

Status: **APPROVED ONCE (RED reviewer a37f03, 2026-12-12).** Baseline `integration/local-20261211`,
head `0113`. Companion to `writer-migration-contract.md` (the category→status table, 518a07): that doc
says *which* status a category takes; **this** doc is the binding security shape each status MUST have.

A migration that CONFORMS to the pattern for its status below is **pre-authorized (AMBER)** — build it,
produce the evidence (§9), send the `writers.json` delta; RED does not re-review it. **RED review is
required again ONLY for** (a) a new authority boundary (new SECURITY DEFINER routine, new grant/EXECUTE,
new RLS policy, new central-authority/R0/R1/financial write), (b) any exception to a pattern below, or
(c) a change to a security invariant in this document. See §10.

Grounded in the shared machinery: `core/joined_command.py::run_joined`, `db/write_guard.py` (the
`TARGET-LOCK-PROTOCOL`), `core/request_session.py` (principals/routing), `sow/approve.py` (commit-first
saga), `connections/rekey.py` (restricted identity). Builders copy these; they do not reinvent them.

---

## 1. Authenticated database identity & restricted privileges
- **Every write runs on a fixed, least-privilege DB LOGIN, never a shared superuser.** Under routing
  (`DB_ROUTING` on) the principal is chosen by purpose: **COMMAND** (human/tenant write), **READ**
  (safe methods), **PRIVATE** (private-actor stores), and the background **restricted LOGINs**
  (tenant_job / platform / sweeper). `RequestSessionMiddleware` sets COMMAND for non-safe methods;
  `auth_scoped`/`private_scoped` open the correct principal's own short session.
- **A COMMAND principal proves its credential before any authority hold (C0).** `write_guard._acquire`
  takes `acquire_credential_receipt` on the fixed binding (login/oid/tenant/generation/purpose) under
  the registry SHARE guard, once per authority, before R0. A direct sessionmaker (tests / routing off)
  carries no binding and skips C0 — tests must still pass the routed PG gate.
- **A writer never selects its own tenant.** Tenant comes from the verified token/route
  (`current_route()` / `bind_request_tenant`), never a request parameter. RLS + the restricted LOGIN
  bound the data the principal can even see.

## 2. Current authority checks INSIDE the transaction (no historical ALLOW)
- Writes go through the **write guard** (`db/write_guard.py`), acquired lazily immediately before the
  first DML and re-verified **under the locks**: tenant ACTIVE, project ACTIVE/undeleted, actor ACTIVE
  & undeleted, every claimed `portal_role` still granted, project membership live (non-admin),
  session lease/admission still valid (R0/R1/R5 via the central authority).
- **Late-expiry recheck:** `recheck_before_commit` re-judges the lease under the held locks with the
  clock read after the statement; an expired/revoked session **rolls back instead of committing**.
- **Stale reads cannot authorize:** every guarded fact is re-read under its lock. A `guard_required`
  session that tries to write without an acquired authority is refused (`_forbidden`) — no raw DML path
  bypasses the protocol (the guard sits at the cursor; ORM flush, core, and raw SQL are all covered).

## 3. Tenant / project isolation & RLS
- RLS + the fixed tenant LOGIN confine every statement to the token's tenant; `info["tenant_id"]` is
  pinned on the session at creation. A project member can **never** widen to tenant scope; cross-tenant
  / tenant-mismatch ⇒ refuse, 0 writes.
- Project-scoped writes re-read project state and (for non-admins) live membership **under the R3/R4
  locks**, not from a cached object.

## 4. Canonical lock ordering & revocation serialization (TARGET-LOCK-PROTOCOL)
- **One order for every writer:** `R2 tenant → R3 project → R4 user/grants (actor + other users, in
  global id order, ONE statement) → R5 session lease → domain rows → audit/outbox → COMMIT`. R0/R1
  (issuer/principal/family, **financial**) belong to the central authority and are NOT taken locally.
- **Lock mode is declared up front.** Rows the writer only reads for authorization are `FOR SHARE`;
  rows it will itself UPDATE/DELETE are `FOR NO KEY UPDATE`, declared via `request_guard_exclusive` /
  `request_guard_users` **before** the first write. A `SHARE→UPDATE` upgrade deadlocks two such
  writers and is a `ProtocolViolationError` (programming error, caught at the cursor).
- **Revocation serializes correctly:** authority changes (revoke, logout-all, deactivate, role/
  membership change, tenant suspension) are UPDATEs of the R2..R5 rows, so they queue behind in-flight
  writers and linearize strictly before/after them. A write is authorized by authority **still held to
  the commit**, never a historical ALLOW.

## 5. Atomic business + audit + journal + outbox (one commit)
- A **joined** writer runs its no-commit apply-path inside `run_joined`, which owns the **single**
  transaction committing: the business rows **+** the audit row (`record(...)`, `<COMMAND>_COMMAND`,
  correlation = operation id) **+** the security lease/journal, together. `commit()` inside the business
  step becomes `flush()` (`JoinedBusinessSession`); `rollback()`/`close()` mid-step is forbidden (such a
  writer must be refactored into an `apply_*` function).
- **Business refusals are isolated:** the business callback runs in a savepoint (`begin_nested`); an
  `ApiError` (404/409/412…) commits only the security journal and returns the precise error with
  `commit_state="yes"`. Any other exception rolls everything back ⇒ 503, no payload leaked.
- **Outbox, not inline side effects:** external effects (notifications, emails, Temporal signals) are
  appended to an outbox row **in the same commit** (ids/counts only, `audit_id` = the fenced activity),
  and delivered after commit (§7). Locks are held only for the short, SQL-only transaction.

## 6. Idempotency, retries, rollback & unknown-commit handling
- Every joined command carries an **idempotency key** (`Idempotency-Key`, 8–128 printable ASCII) and a
  **command digest** (`sha256([command, payload])`). Replay of the same key ⇒ `Outcome.REPLAY/CONFLICT`
  ⇒ **409**, the business step is not re-run. `DENY` ⇒ 401. Open failure (no principal) ⇒ 401,
  `commit_state="no"`.
- **Unknown commit is surfaced, never guessed:** `receipt.security.committed` is `no | yes | unknown`
  and is attached to every refusal (`commit_state`); a client/worker retrying MUST treat `unknown` as
  "may have committed" and rely on the idempotency key, not re-issue blindly. Conditional UPDATEs (the
  `update_user_if` / `row_version+1 WHERE … AND <when>` shape, #429) make parallel first-requests
  converge so a post-change effect (an audit event) fires **exactly once**.

## 7. Commit-first external execution & publication fencing (`external_effect_saga`)
- **Commit first, signal after (A-03).** The row commits; the external effect is sent afterwards, outside
  the lock, exactly-once via a **claim** (`sow/approve.py::_claim` → `claim_delivery(id, now, STALE)`,
  `FOR UPDATE SKIP LOCKED`, a claim older than `CLAIM_STALE` belongs to a dead process). A failure in the
  gap leaves the row saved with `signal_sent_at` NULL; a worker schedule (`redeliver_pending`) re-sends;
  a row already sent is never sent twice. Re-issuing with the same hash is a 200.
- **Publication fencing (derived_publication):** derived rows publish behind the existing
  retire-by-source + **source-epoch fence** (the `llm_derivatives` machinery); a sweeper runs as a
  restricted identity and never publishes rows from a superseded source epoch.

## 8. Per-status required shape (copy the template; conforming = AMBER)
- **joined** — apply-path via `run_joined`, purpose COMMAND, role per the route. One commit (business +
  audit + lease + journal). Templates: `admin_licenses/service.py::apply_put`,
  `identity/approval_service.py::confirm`. Used by **customer_command** (purpose `command`) and
  **privileged_admin** (purpose `privileged_admin`, authz-first: unauthorized ⇒ 0 writes).
- **restricted_identity** — runs under a fixed restricted LOGIN (tenant_job / platform / sweeper), no
  human actor; the committed fact + tenant fence is the authority; idempotent, audited, tenant-scoped.
  Templates: `connections/rekey.py::rekey`, `identity/invitation_discovery.py::discover`. Used by
  **tenant_job**, **derived_publication** (sweeper), **platform_maintenance** (real writes).
- **external_effect_saga** — §7: post-commit external effect with an exactly-once claim. Template:
  `sow/approve.py::_claim`.
- **exempt** — not a real DB writer, or read-only commit / platform-internal / test helper. **REASON
  REQUIRED.** Templates: `analytics/posthog.py::send`, `core/job_command.py::run_job_activity`.
- **primitive → exempt** — a repository method that ONLY ever runs inside an already-authorized
  joined/restricted writer. Reason: "repository primitive, protected by its joined-command callers",
  **only after confirming every caller is a migrated writer** (dependency map in the evidence).

## 9. Evidence REQUIRED before a `writers.json` delta is applied
1. `python -I scripts/writer_inventory.py --check` shows the writer moved OFF `unmigrated` to the
   declared status (and the category summary count dropped).
2. **PG acceptance tests, all three kinds**, in the existing style, run on the routed PG gate:
   - **positive:** authorized ⇒ exactly one write + exactly one audit row.
   - **negative:** unauthorized / revoked mid-flight / cross-tenant / expired lease ⇒ **0 writes**.
   - **concurrency:** parallel callers ⇒ the invariant holds once (one activation / one LOGIN / one
     signal); a `FOR NO KEY UPDATE` writer does not deadlock a concurrent one.
3. For a **primitive→exempt**: the caller dependency map proving every caller is a migrated writer.
4. The `writers.json` delta (`name → category/status/note`) sent to the RED/central owner (a37f03).
   **Builders never hand-edit `writers.json`;** the owner applies it. Reduction is by **verified
   implementation**, not metadata reclassification.
5. No new migration unless truly needed; if one is needed, request the next number from the central
   owner (head `0113`) — central sequencing. No hand-edit of a reviewed routine/grant/RLS without RED.

## 10. What still needs RED (do NOT self-approve)
- **authority (9)** and **financial (7)** — every write that GRANTS/mutates authority (session,
  credential, epoch, grant, role) or touches the finance authority (reservations, admission, metering,
  ledger, quotas, provider verification, reconciliation). Each is reviewed individually; the finance
  authority **contract** must be posted first (next RED deliverable) before financial writers conform.
- **Any NEW** SECURITY DEFINER routine, grant/EXECUTE/exposure change, RLS policy, or R0/R1/central-
  authority write inside a migration — RED regardless of category. A migration that only CALLS existing
  routines and adds no grant is AMBER.
- **Any exception** to §§1–8 for a specific writer, or **any change** to an invariant in this document
  — RED. Approving a pattern here does not pre-approve a writer that deviates from it.

## 11. Non-negotiable boundaries
Existing architecture + engineering standards preserved; **local-only** authorization boundary — no
remote push, no live DB, no destructive cleanup. A migration that weakens isolation, lock ordering,
the commit-first rule, or the authority recheck is rejected on sight, whatever its category.
