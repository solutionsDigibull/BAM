# RED CANDIDATE — JOB run lineage (A6/A7), branch `candidate/a6-lineage` (NOT landed)

Builder 10e850. Owner direction approved 2026-12-13; **independent security review still mandatory**. Provisional
migration number 0114 (the central owner assigns the real one). No live DB, nothing pushed.

## Identity convention found in the code (changes the bind design; needs reviewer confirmation)
A run's grant is keyed by SBAM's server-minted `run_id` (carried in `RunInput`, generated deterministically in workflows with `workflow.uuid4()`; the grant
column is named `temporal_run_id` but holds this id — see exports: `JobRunRef(tenant, export_workflow_id(run_id), str(run_id))`), NOT by the Temporal-assigned run id.
So a parent DOES know the child's run id before the child starts. The INTENT therefore stores the child's `workflow_id` AND the `expected_run_id` the parent minted;
`bind_job_child_run_v1` accepts ONLY that run id (a fabricated run id binds nothing) — this closes residual 1 below without trusting the worker's claim.
If the reviewer wants Temporal's own run id as extra evidence it can be added to bind later.

## Design change vs the approved `grant_ref` plan (needs reviewer confirmation)
Temporal gives every activity its OWN `workflow_id`/`run_id` (`activity.info()`), so the activity never has to present a
`grant_ref`. `job_run_capture_v1(workflow, run)` and `apply_job_operation_v1` keep their signatures; internally they
resolve the caller's identity to its grant through `bam_auth.job_root_v1`: a direct grant, else a BOUND lineage row.
Unregistered identity => refused. **No DTO field, no bearer token.** (`RunInput`/`TransitionRequest` unchanged.)

## Schema (migration 0114, provisional)
* `job_run_lineage(grant_id, workflow_id, run_id NULL, parent_workflow_id, parent_run_id, operation_scope, state INTENT|BOUND, TenantOwned cols)`;
  composite FK (tenant_id, grant_id) -> `job_run_grants(tenant_id, id)` (new UNIQUE on the grant table);
  unique (tenant, workflow, run) where run set; unique (tenant, workflow) where INTENT; CHECKs: BOUND <=> run set, INTENT has parent, scope shape.
* `job_spawn_policy(parent_scope, child_scope)` seeded: pipeline->ingest_version, pipeline->sub_skill_build, masters_scan->master_document.
Both routine-only (policy catalog `_S` / `_PC`, production_boundary `_NO_WRITE`, legacy sbam_app REVOKE).

## Routines (bam_auth, owner bam_auth_owner, SECURITY DEFINER, fixed search_path, PUBLIC revoked, tenant from caller_tenant_v1)
| routine | EXECUTE | does |
|---|---|---|
| `create_job_root_lineage_v1(wf, run, scope)` | COMMAND | ROOT row for a live grant of this tenant; idempotent; refuses scope change |
| `register_job_child_intent_v1(parent_wf, parent_run, child_wf, child_run, child_scope)` | JOB | runs `job_run_capture_v1` on the PARENT (current authority, locks held), parent must be a BOUND member, `job_spawn_policy(parent scope, child scope)` must allow it, child workflow id must not belong to another grant, bounded tree (500), persists INTENT with the expected child run id (idempotent) |
| `bind_job_child_run_v1(child_wf, child_run)` | JOB | needs an INTENT for that workflow id AND `child_run = expected_run_id`; re-captures the PARENT's current authority; inserts BOUND row; idempotent |
| `job_root_v1` (internal) | none | identity -> root grant identity or refuse |
Changed: `job_run_capture_v1` / `apply_job_operation_v1` resolve via `job_root_v1`; a descendant's journal id is `wf:run:activity`.
Lock order unchanged (parent capture first); one grant => revocation, tenant suspend, project archive, user disable and lease expiry
cascade to the whole tree with no extra code; a child can never outlive the grant (`lease_until`/`max_until` are the grant's).

## Tests (`tests/unit/test_job_lineage_postgres.py`, 6 pass; job/authority/catalog suites 172 pass)
lin01 happy tree + intent-alone-grants-nothing + replay + id namespacing; lin02 bearer negatives (stranger, foreign tree claiming an id,
unregistered bind, run id under another workflow, guessed parent run); lin03 spawn policy (membership alone insufficient; child has no spawn
authority; root scope decides); lin04 revoke / archive cascade, revoked tree binds and registers nothing; lin05 lease expiry; lin06 root writer is COMMAND-only, grant without root row spawns nothing.

## Known residuals / open review points
1. **Bind evidence.** Resolved by `expected_run_id` (above): the bind can only confirm the run id the authorized parent minted. Remaining: a compromised worker could
   bind that SAME intent early (harmless: it is the parent-authorized identity); Temporal-side evidence (describe by deterministic id) is an optional reconciler.
2. Not yet done: mint grant + root lineage in `pipeline/joined.py::commit_start`; the parent-activity register step before `start_child_workflow`
   and child first-activity bind (workflow edits are replay-incompatible: drain in-flight workflows first, new workflows only); crash/duplicate/unknown-outcome reconciler;
   TENANT_DURABLE system-start path for sweeps (A7) — grant creation for it needs a system caller that does not exist yet.
3. Missing identity fails closed (refusal); no compatibility shim. Rollout: drain -> migrate -> deploy workers -> start new runs.

## Slice E on top of the lineage (same candidate branch)
* `pipeline/joined.py::commit_start` now mints, in the SAME joined commit as the state transition, a USER_ATTRIBUTED grant (`pipeline-<project>`, the server-minted `run_id`, 24h) and the ROOT lineage row (scope `pipeline`). pip08.
* DTO diff (replaces `grant_ref`): `TransitionRequest.run_id: UUID | None = None` (the workflow's own server-minted run id; set by `ProjectPipeline` and `SubSkillBuild`). Not an authority: the activity takes its workflow id from Temporal (`activity.info()`),
  the database resolves (workflow, run) through the lineage and re-judges everything on each call. Missing under routing => `TransitionRefused` (non-retryable, fail closed). Workflow edits are replay-sensitive: drain in-flight workflows first.
* `workers/pipeline_state.py::apply_pipeline_transition`: routed => `run_job_activity` (C0, capture, journal slot `transition:<idempotency key>`, savepoint, one commit; the state-machine `commit()` becomes a flush); not routed => unchanged legacy path. ps01-04: positive + replay, revoked / unregistered / identity-missing / archived => 0 writes, 3-way race applies once (3 runs, no deadlock).
* Still to do: `register_child_intent` activity before each `start_child_workflow` and the child's first-activity `bind_child_run` (workflow edits), then the other ~50 Bar-2 writers use the same `_fenced` shape.
