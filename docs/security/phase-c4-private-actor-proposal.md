# Phase C4 proposal (DRAFT for review): private-actor data under the run authority

Status: proposal only, no code. Builds on the approved C-UPLOAD contract and the 0106 job authority.

## Problem
1. **Notifications from a job.** `notifications` is a PRIVATE-actor store: only the PRIVATE principal writes it, and a JOB
   can neither write it nor list the project's members. Under the job authority the 'Export ready' notification is
   therefore skipped (`ExportSteps`, fenced mode). The same gap hits every worker that notifies (pipeline, build, SOW).
2. **Derived-data lineage (M7 open items).** `embedding_cache` is tenant-wide with no lineage or fence; assistant
   threads/drafts have no private owner; SOW/export artifacts have no source lineage; no call site sets
   `visibility="PRIVATE"` (`docs/security/derived-data-inventory.md`).
3. **Holder-bound private access.** A private object must be readable only by its owner's current session, never by a
   signed link alone, a project member or a job.

## Proposed shape (reuse, no new routine unless review finds a privilege-granting write)
**C4a: notifications through an intent outbox.** The job appends a project-level notification INTENT in its fenced
transaction (type, project id, workflow id, params: ids only, no content) using the existing append-only
`notification_outbox` pattern (JOB already holds INSERT for append-only evidence). A PRIVATE relay (a PRIVATE joined
command per tenant, on the PRIVATE group's existing narrow authority: C0 'private', capture, lease mutation) reads
undispatched intents, resolves the CURRENT recipients (project members, still active) and inserts the per-user
notification rows, marking the intent dispatched in the same transaction. Effects: the job never touches a private store
or the member list; recipients are decided at delivery time under the PRIVATE authority; a crash re-delivers idempotently
(`insert_if_new` per recipient and intent). Open choice: reuse `notification_outbox` (its `audit_id` FK means each intent
needs an audit row, which the fenced transaction already writes) or add a dedicated intent table. Recommendation: reuse.

**C4b: private-owner lineage.** Add the owner and visibility to the three OPEN stores in the order of exposure:
assistant threads/drafts (owner = the user; PRIVATE by default), `embedding_cache` (scope key gains project and
visibility; retire by source like `llm_derivatives`), SOW/export artifacts (source-version lineage + the existing
publication fence by source epoch). Each is a migration plus the lineage writer; the fence and the retire-by-source
machinery already exist for `llm_derivatives`.

**C4c: holder-bound private reads.** Private objects are served only through a PRIVATE joined read that re-checks the
caller's CURRENT session and ownership; signed links for private objects stay bound to (user, session, tenant) and are
refused for any non-owner even inside the project.

## Acceptance (PG, same style as C1-C3)
Revoked/unauthorized => 0 rows and 0 deliveries; a job cannot read or write a private store or list members; relay crash
and replay => one notification per recipient; cross-tenant, cross-project and cross-user negatives for every store;
evidence rows carry ids and counts only.

## Questions for the reviewer
1. C4a: reuse `notification_outbox` (recommended) or a dedicated intent table?
2. Order: C4a first (it unblocks the export notification and every worker notification), then C4b assistant threads?
3. Is a per-tenant PRIVATE relay (a worker that checks out the PRIVATE principal) acceptable, given PRIVATE is otherwise a
   request-scoped purpose? If not, the relay must be a definer routine run by the JOB (privilege review).
