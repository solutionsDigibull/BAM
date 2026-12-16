# JOB authority: durable job execution is authorized by the RUN, not by a human session

Status: owner-approved design (2026-12-10). The SQL routines are security-critical: the independent
review gate in `auth-command-boundary.md` still applies before activation. Nothing here weakens an
existing guarantee: the human joined command, the PRIVATE amendment and the COMMAND routine surface are
unchanged.

## 1. The distinction

| | interactive command | durable job |
|---|---|---|
| authority | the caller's CURRENT session (issuer/principal/family epoch, admission, lease) | the RUN's grant: tenant ACTIVE, project eligible, run live, lease unexpired, not revoked |
| runs on | COMMAND (or PRIVATE) root | JOB root (tenant-specific JOB LOGIN) |
| attribution | the user | `job:<workflow>/<run>/<activity>`; the origin user is recorded as `on_behalf_of`, never as authority |
| ordinary logout | refuses the next command | no effect |

A worker must not receive COMMAND credentials to bridge a missing authorization, and a job never
fabricates a human issuer/family.

## 2. Authority classes of a run grant (`authority_class`)

1. `TENANT_DURABLE` - system/scheduled/tenant-owned work (purge, sweeps, mirror, reconcilers). Revoked
   only by tenant suspension or erasure, an explicit cancel, or lease expiry.
2. `USER_ATTRIBUTED` - the default for a human-started pipeline/ingest/build/SOW generation. The run is
   owned by the tenant and project, NOT by the user's session: ordinary logout and logout-all do not
   kill it (legitimate durable work survives). It IS revoked when the ORIGIN user's authority over the
   project ends: assignment removed, account disabled, tenant binding retired, operator disable/MFA reset
   of that principal - continuing would act for someone no longer authorized.
3. `SESSION_BOUND` - work that acts with the live user session (interactive agent runs reading private
   actor data). Revoked by any revocation of that session family, including logout and logout-all.

| event | TENANT_DURABLE | USER_ATTRIBUTED | SESSION_BOUND |
|---|---|---|---|
| logout (one session) | continues | continues | revoked |
| logout-all / principal revoke | continues | continues | revoked |
| origin user disabled / unassigned / binding retired / operator disable | continues | revoked | revoked |
| tenant suspended | revoked | revoked | revoked |
| project archived (or erased) | revoked unless the job is the project's own cleanup | revoked (same) | revoked |
| explicit cancel (by an authorized human or system) | revoked | revoked | revoked |
| lease expired | revoked | revoked | revoked |

## 3. Enforcement: one fence, held through the commit

Each job activity runs ONE joined JOB command (the human `run_joined` model, purpose JOB):
C0 (job credential proof) -> boundary probe -> `job_run_capture_v1(workflow_id, run_id)` -> business
savepoint -> audit -> job journal -> one commit.

`job_run_capture_v1` (SECURITY DEFINER) takes, in the approved order, tenant FOR SHARE -> project FOR SHARE
-> the run grant FOR SHARE (and, for USER_ATTRIBUTED / SESSION_BOUND, the origin assignment / family
revision it depends on) and HOLDS them to COMMIT. It refuses (`SBAUT`, non-retryable) unless the tenant
and project are eligible, the grant exists for exactly that tenant/project/run, is not terminal or revoked,
the lease is unexpired and the class-specific origin authority is current.

Every revocation writer (cancel, tenant suspend, project archive, user disable/unassign, principal
revoke for SESSION_BOUND runs) takes the SAME rows FOR UPDATE in the SAME order. Consequently a
revocation either WAITS for the in-flight activity's commit (the activity finishes atomically) or WINS
and the activity is refused with nothing committed. Retries after revocation never reopen authority.

**Finish-then-refuse, not kill-mid-flight.** An in-flight activity is not torn down by SQL; its own
transaction either commits under the fence or is refused. Temporal cancellation is delivered best-effort
AFTER the revocation commits (signal/cancel), but the database fence is the authority.

## 4. Lease lifetime and renewal

`lease_until = min(started_at + max_run(workflow type), workflow deadline)`, default `max_run` 24 h.
Renewal happens only inside a successful job command (`apply_job_operation_v1` extends by at most 30 min,
never past `started_at + max_run`) and only while the grant is valid; a revoked or expired grant cannot be
renewed. The clock is the database clock; the recovery permit and clock are rechecked after waits and
after the final flush.

## 5. Partial results, idempotency, external effects

- Committed activity outputs are retained as real results; the run is marked `REVOKED`/`CANCELLED` with
  the reason; uncommitted work is rolled back by the refusal.
- Derived output is published only if its source epoch is still current (existing publication fence).
- `job_operations` (tenant, run, activity, attempt, fingerprint, outcome) is unique on
  (tenant, run, activity): a retry of a committed activity returns the retained outcome (REPLAY), never a
  second effect; the fingerprint binds command + payload.
- External effects (provider calls, object-store writes): a CLAIMED or UNKNOWN effect is never refunded or
  repeated by a retry; late denial rolls back new uncommitted intent only. A revoked run gets one bounded
  `on_revoked` cleanup activity under a purpose-limited CLEANUP grant (delete/mark its own run's artifacts
  only) so revocation cannot strand work.
- Audit: actor `job:<workflow>/<run>/<activity>`, `on_behalf_of` = origin user, correlation = the job
  operation id (the same id as the journal row).

## 6. Database boundary (narrow)

- New routines in `bam_auth` (owner `bam_auth_owner`, fixed `search_path`, PUBLIC revoked):
  `assert_job_credential_v1` (the C0 body bound to `'job'`), `job_run_capture_v1`,
  `apply_job_operation_v1` (journal + lease renewal), and `revoke_job_run_v1` (for the revocation writers,
  granted to COMMAND only).
- The JOB runtime group gets EXECUTE on exactly the first three plus the own-tenant journal interface (RLS
  scope policy, SELECT, no DML). It gets NO COMMAND/PRIVATE/admit/revoke/hold/operator routine and no
  authority-table DML. JOB raw domain-table DML is unchanged; the guarantee holds for writers moved onto
  `run_job` (all-writer participation is the ongoing migration, ~103 writers).
- New tables: `job_run_grants` (tenant, project, workflow_id, run_id, authority_class, origin_user,
  origin_family, started_at, lease_until, revoked_at, revoke_reason, revision) and `job_operations`.
  `temporal_runs` is the existing anchor; the grant is created in the same transaction as the run row.

## 7. Implementation order

1. This contract + migration (`job_run_grants`, `job_operations`) + SQL routines + static tests.
2. `JobCommandRuntime`/`run_job` (purpose JOB) + run-aware interceptor (publishes workflow/run/activity
   ids) + boundary probe.
3. Revocation writers (tenant suspend, project archive, user disable/unassign, principal revoke,
   explicit cancel) take the fence rows FOR UPDATE in order.
4. Real-PostgreSQL proof: command-first (revoker waits then wins), revocation-first (activity refused,
   nothing committed), replay, wrong tenant/project/run, expiry, logout does not kill TENANT_DURABLE /
   USER_ATTRIBUTED, logout-all kills SESSION_BOUND, origin-user disable kills USER_ATTRIBUTED.
5. Vertical slice on ONE writer (`apply_pipeline_transition`), then the mechanical migration of the
   tenant_job / derived-worker writers.


## Tenant-scope runs (migration 0110, reviewed 2026-12-12)
A run grant's `project_id` may be NULL for `TENANT_DURABLE` and `USER_ATTRIBUTED` runs (work that belongs to the tenant, e.g.
the tenant-wide masters import). `SESSION_BOUND` still requires a project. The capture routine skips the project lock for a
NULL project; the tenant stays locked FOR SHARE and must be ACTIVE. A tenant-scope `USER_ATTRIBUTED` origin must be an
ACTIVE `sbam-admin` at creation and at every capture (project membership never grants tenant-wide authority). Downgrade of
the migration is refused while tenant-scope grants exist.
