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
2. **PRIVATE relay (dispatch — RED, this contract).** A per-tenant worker that checks out the PRIVATE
   principal and runs as a joined PRIVATE command (C0 `'private'` via `assert_private_credential_v1`,
   capture, lease mutation — same credential path as `assistant/joined.py` and `connections/joined.py`). It
   reads undispatched intents for its own tenant, resolves recipients at dispatch time, inserts the per-user
   `notifications` rows, and marks the intent dispatched — all in one transaction.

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

## writers.json delta (Manish sends to the central owner; do not hand-edit)
- New entry: the relay joined command (e.g. `notifications/relay.py::dispatch`), purpose `private`, joined,
  reason: "PRIVATE relay — fans a dispatched notification_outbox intent out to the project's current members;
  the only cross-user PRIVATE write, bounded to notification rows derived from a tenant's own intent."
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
Only the relay command above and its writers.json entry. Once it conforms to these bounds, conforming
implementation is AMBER (tester-verified) and does not need a further per-routine review.
