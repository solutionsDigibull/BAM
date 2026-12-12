# Phase C contract (DRAFT for review): authorization before scan, quarantine and write

Scope: masters workbook import, master-document attach, `POST /admin/masters/parse`, and version exports.
Reuses the established patterns; adds no new authority mechanism. Status: APPROVED (reviewer 8cfc33 category approval; substitute reviewer 518a07 approved the tenant-scope delta below). Implemented for project-scoped AND tenant-wide masters import/attach and project-scoped exports.

## What exists today (verified in the tree)

| Path | Authorization | Order today | Gap against the writer contract |
|---|---|---|---|
| `POST /admin/masters/import`, `/admin/master-documents` (202) | `Admin` role dependency + `_precheck` (project active, size, type) on the legacy request session | store UNSCANNED bytes -> audit `MASTERS_SCAN_ACCEPTED` (separate statements) -> start `MastersScanImport` -> activity: clamd, parse, write | not a joined command (no central authority fence/lease, no acr policy); store and audit are not atomic; the activity trusts the user fields copied into its input and re-checks nothing at execution; `masters.importer/documents/repository/scans` writers are `unmigrated` |
| `POST /admin/masters/parse` (sync) | `Admin` role dependency | clamd scan in the request, then parse | the scan (egress to clamd, quarantine writes) runs under the request session only |
| exports `POST .../export` / `GET` | FDE `active_project` | start run; the worker writes the bundle | worker writer `unmigrated` (`tenant_job`); GET relies on a signed link's holder |
| `filetypes` import (platform, 0108) | operator authority | `operator_authorize_v1` first, THEN scan/quarantine, then routine writes + audit + journal | the reference pattern |

## Contract

**R. Request = one joined command (`masters_scan_request`)**, same shape as `invite_via_runtime` (fcd5afd1):
1. Full authorization first: session/lease, tenant admin role, acr policy (see Q1), project active and
   assigned. A refusal is 401/403/404 with NO bytes stored, NO clamd call, NO workflow, zero rows.
2. In the SAME transaction: the intent row (`MASTERS_SCAN_ACCEPTED`, scan id `uuid5(tenant, key)` unchanged,
   server operation id), the job-run grant (`create_job_run_grant_v1`, existing COMMAND routine) that becomes the
   activities' authority, and the quota/admission hook (Phase D). Keys `<key>:request`.
3. Outside any lock: store the bytes under the scan's own scope (unchanged), start the workflow with the
   deterministic id (conflict = reconcile, never a second start). A definite failure writes `*_ABANDONED` and
   removes only the scan-scope bytes it can prove are its own; an ambiguous one is left for the sweep.

**S. Scan = authorize again, then scan.** The first statement of the activity is a JOB-authority check
(`apply_job_operation_v1` with the run grant, existing): tenant active, project active, grant not revoked, and
the ORIGIN ACTOR still an active admin of this tenant. Only then clamd. A queued upload of a revoked admin is
never scanned, parsed or written. Infected => quarantine record + audit through the same journaled slot;
clamd unavailable => retry, never a pass (unchanged).

**W. Write = tenant JOB under the run lease**, journaled per (run, activity); commit-time revalidation of
tenant/project/actor state. Masters rows (`importer`, `documents`) keep their validating service code; what
changes is the principal and the journal. No new SECURITY DEFINER routine is proposed unless review finds a
privilege-granting write (masters entries are tenant data, not roles).

**Parse (sync).** Keep read-only, but authorize through the joined read authority before reading the body
into clamd, bound by a per-actor budget (durable, derived from the audit/journal like the approval budget) so
the endpoint cannot be used as an unbounded scan oracle.

**Exports.** `POST` = joined command with a run grant (frozen-version check inside); the activity authorizes
through the grant before collecting, publishes the artifact fenced by the source-version epoch (Phase C lineage),
and `GET` re-checks current authority at redirect time (not only link validity) and binds the link to
(user, tenant, project). Cross-tenant and cross-project negatives are acceptance tests.

## Invariants (each gets a PG acceptance test)
1. Unauthorized or revoked caller => 0 bytes stored, 0 clamd calls, 0 rows, no workflow.
2. Revoked between request and scan => the activity refuses before clamd; the scan ends FAILED, nothing written.
3. Concurrent identical key => one scan, one run, one write set; crash at any step resumes, never duplicates.
4. An object is never readable across tenant or project, by scan id, storage key or signed link.
5. The scan/quarantine/write evidence carries counts and ids, never content or file names.

## Questions for the reviewer
1. Assurance: require acr 2 for `IMPORT` in `APPLY` mode and for document attach (privileged tenant-data
   change), none for `VALIDATE_ONLY` and parse?
2. Keep the audit rows as the scan's state (today), or add an operation table like provisioning? Proposal: keep
   audit-as-state; the deterministic scan id and the run grant are the durable identity.
3. Confirm the existing JOB run-grant authority (migration 0106) is the right activity authority, rather than a
   new routine, for masters and exports.
4. Phase C lineage (private-owner / holder-bound access) is a separate batch after this contract; agree?

## Approved delta: tenant-scope run grants (migration 0110)
`job_run_grants.project_id` may be NULL for TENANT_DURABLE and USER_ATTRIBUTED runs only; SESSION_BOUND always needs a
project (routine guard, ORM and DB CHECK). A tenant-scope USER_ATTRIBUTED run needs an ACTIVE `sbam-admin` origin at create
AND at every capture; a project membership never substitutes. `create_job_run_grant_v1`, `job_run_capture_v1`,
`renew_job_run_v1` and `revoke_job_run_v1` skip only the project lock when the project is NULL (tenant stays locked and
ACTIVE-checked, lock order unchanged). Tenant-wide masters import/attach use this. Audit rows carry the validated
extension, never the file name (decision of 2026-12-12).
