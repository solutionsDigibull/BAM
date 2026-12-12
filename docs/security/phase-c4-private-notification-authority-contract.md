# Phase C4 — PRIVATE notification-relay authority contract (REVIEWER-OWNED, RED gate)

Status: ACCEPTED contract (substitute reviewer, 2026-12-12). Supersedes the open C4a question in
`phase-c4-private-actor-proposal.md`. Builds on the 0106 job authority, the C-UPLOAD contract, and the
PRIVATE C0 routine `bam_auth.assert_private_credential_v1` (`db/auth_command_sql.py`). No new SECURITY
DEFINER routine is authorized by this contract; a new *joined PRIVATE command* is. The build is unblocked
the moment the bounds below are met; integration still goes through 191744.

## Why a contract is needed
`notifications` is a PRIVATE-actor store. Today the PRIVATE purpose writes only the owner's own private
rows, bound to the owner's live session (assistant threads/drafts, connections). A JOB can neither write
`notifications` nor list a project's members, so the "Export ready" notification is skipped under the job
authority (`ExportSteps`, fenced mode). Closing that gap introduces ONE new write pattern — a relay that,
under the PRIVATE purpose, writes notification rows keyed to *other* users (the recipients). That is the
only privilege-granting novelty here, so it is pinned below; everything else reuses approved machinery.

## The two actors and the boundary between them
1. **JOB side (intent append — AMBER, build now).** In its fenced transaction the job appends ONE row to the
   existing append-only `sbam.notification_outbox` (JOB already holds INSERT for append-only evidence):
   - `type` = `notification_intent.<kind>` (e.g. `notification_intent.export_ready`).
   - `payload` (JSONB) = ids and counts ONLY: `{project_id, workflow_id, kind, ref_ids:[...]}`. No document
     content, no filename, no free text — consistent with the C-UPLOAD evidence rule and the
     `MASTERS_SCAN_ACCEPTED` filename decision (opaque ids only in durable records).
   - `audit_id` = the fenced audit row the activity already writes (satisfies the existing
     `fk_notification_outbox_audit_id_audit_log`; no schema change, no dedicated intent table).
   The job NEVER reads the member list and NEVER writes a `notifications` row.
2. **PRIVATE relay (dispatch — RED, this contract).** A per-tenant worker running under a new
   `run_private_relay` runner — the PRIVATE twin of `run_job_activity`. It takes a C0 receipt bound to
   `'private'` (`assert_private_credential_v1`, already installed), crosses the execution boundary, then runs
   one transaction: read undispatched intents for its own tenant, resolve recipients at dispatch time, insert
   the per-user `notifications` rows, and mark the intent dispatched.

   **Correction (2026-12-12, builder 01 found it): there is NO capture and NO lease mutation for the relay,
   because there is no human actor.** The human-joined PRIVATE commands (`assistant/joined.py`,
   `connections/joined.py`) authorize a `CurrentUser` through that user's live admission and lease; a standing
   worker has no session to capture. This is the same shape as the JOB authority, which also has no human
   actor. The authority for the fan-out is the **committed intent itself**: it belongs to the relay's tenant
   (enforced by the fixed-LOGIN barrier + RLS on the PRIVATE credential, exactly like `run_job_activity`'s
   tenant fence), and its `audit_id` ties it to an already-authorized fenced activity. No lease is needed
   because there is no long-running delegated authority — each dispatch is one short transaction over an
   already-committed fact.

A per-tenant PRIVATE relay is **acceptable** (answering proposal Q3) under, and only under, these bounds.

## Bounds the relay MUST satisfy (the reviewed contract)
- **Tenant-fenced.** Every statement keys on `caller_tenant_v1()`. The relay can never read an intent or
  write a notification outside its own tenant.
- **Derived-only cross-user write.** The ONLY cross-user write the PRIVATE purpose gains is a `notifications`
  row whose `(recipient, project, ref)` is derived from a dispatched `notification_outbox` intent of the same
  tenant. The relay may write NO other private store; assistant threads/drafts and connections stay bound to
  their owner's live session, unchanged. State this as the invariant in the command and assert it in tests.
- **Recipients decided at delivery time.** Recipients = CURRENT active `project_members` of
  `payload.project_id` (not frozen at intent time). A user who left the project between intent and dispatch
  receives nothing; a user who joined is eligible. Membership is read FOR SHARE in the dispatch transaction.
- **Exactly-once, idempotent.** One notification per `(intent_id, recipient_user_id)` via `insert_if_new`.
  The intent is marked `dispatched_at` in the SAME transaction as the recipient inserts, so a relay crash
  re-runs the whole set and re-delivers exactly once (no double rows, no lost recipient).
- **Evidence ids/counts only.** Any audit/evidence the relay writes carries ids and counts only.
- **No project_id leak across scope.** A tenant-scope intent (no project) is not valid for member fan-out;
  `payload.project_id` is required for a member-fan-out kind and validated non-null before resolving members.
- **Type allowlist.** The relay dispatches only intents whose `type` is on an explicit member-fan-out
  allowlist (initially `notification_intent.export_ready`). An intent of an unknown/future type is left
  undispatched, not errored and not swept — so a later intent type that must NOT fan out to members can never
  be dispatched by this relay by default.
- **Concurrency-safe selection.** Undispatched intents are selected `FOR UPDATE SKIP LOCKED` so parallel
  relay instances never contend on or double-dispatch the same intent. Correctness does not depend on this —
  `insert_if_new` per `(intent_id, recipient)` plus marking `dispatched_at` in the same transaction is the
  backstop — but it avoids wasted work and duplicate attempts.

## Build order (answering proposal Q1/Q2)
- Q1: **reuse `notification_outbox`** — accepted. No dedicated intent table.
- Q2: **C4a first** (unblocks the export notification and every worker notifier: pipeline/build/SOW), then
  **C4b** private-owner lineage in exposure order (assistant threads/drafts → `embedding_cache` →
  SOW/export artifacts), then **C4c** holder-bound reads.

## C4b and C4c (AMBER — conform to existing machinery, no new authority)
- **C4b lineage.** Add owner + visibility to the three OPEN stores; retire-by-source reuses the
  `llm_derivatives` sweep (`llm/derivative_sweep.py`); publication stays fenced by source epoch. Each is a
  migration plus a lineage writer — template-conforming, tester-verified.
- **C4c holder-bound reads.** Private objects are served only through a PRIVATE joined read that re-checks
  the caller's CURRENT session and ownership; signed links for private objects stay bound to
  `(user, session, tenant)` and are refused for any non-owner even inside the project — the same binding
  already shipped for export download (`storage/router.py`). No new authority surface.

## writers.json / exposure delta (Manish sends to the central owner; do not hand-edit)
- New entry: the relay runner/command (e.g. `notifications/relay.py::dispatch` via `run_private_relay`),
  purpose `private`, reason: "PRIVATE relay — fans a dispatched notification_outbox intent out to the
  project's current members; the only cross-user PRIVATE write, bounded to notification rows derived from a
  tenant's own committed intent; no actor, no capture, no lease."
- **PRIVATE exposure change (RED, approved):** grant PRIVATE `UPDATE(dispatched_at, attempts, last_error)` on
  `sbam.notification_outbox` — column-scoped, delivery-progress only. PRIVATE must NOT gain UPDATE on
  `type`, `payload`, `audit_id`, `tenant_id` or `created_at`, so it can never rewrite an intent, only mark
  delivery. PRIVATE keeps its existing SELECT on `notification_outbox` and `project_members` and write on
  `notifications`; it needs no other table.
- The JOB-side intent append is covered by the existing `notification_outbox` append-only evidence authority
  (no new entry); confirm with the central owner whether the fenced activity's writer already lists it.

## Acceptance (PG, C1–C3 style)
- A JOB cannot write `notifications` nor list members (negative, routine-level).
- Export (and one worker notifier) appends exactly one intent; the relay delivers one notification per
  CURRENT active member; a user who left the project gets none; a user who joined does.
- Relay crash mid-dispatch then replay ⇒ exactly one notification per recipient, intent dispatched once.
- Cross-tenant, cross-project, cross-user negatives for the relay; the relay cannot write assistant/
  connection private stores.
- A member-fan-out intent with a NULL `project_id` is refused.
- Every evidence/intent row carries ids and counts only (extend the sw07-style assertion).

## Still RED after this contract
The `run_private_relay` runner, the relay command above, and the column-scoped PRIVATE `UPDATE` exposure on
`notification_outbox`. Once they conform to these bounds, conforming implementation is AMBER
(tester-verified) and does not need a further per-routine review.
