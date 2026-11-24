# A Temporal workflow is stuck (E16.6)

Issue E16.6 (#145); design TD §13 (`docs/design/13-temporal-design.md`). **Written, not drilled:** no stuck-workflow drill has been run on staging. Record the first one in the release PR (see `docs/uat/readiness-checklist.md`).

## Symptoms

- Grafana alert `sbam-temporal-schedule-to-start`: "Tasks wait more than 2 minutes for a worker on queue `<queue>`" (workers down, saturated or not polling).
- Grafana alert `sbam-build-stage-stuck`: a running Sub-Skill build has not changed stage for 30 minutes. A build that waits for the FDE (a repository answer, a Retry, a held patch) is not counted.
- A run stays `RUNNING` in the workbench far longer than its stage should take: `GET /api/v1/projects/{p}/runs/{run_id}` still says `RUNNING`.
- The API answers 503 `ORCHESTRATOR_UNAVAILABLE` when it starts or signals a run (Temporal is unreachable or refused the call; nothing was started or written).

## Impact

Work in the stuck stage stops. Other projects and other queues are not affected unless the whole `temporal` service is down. Activities are idempotent and Temporal keeps the history, so waiting or retrying loses nothing.

## Names used below

Workflow ids (`server/contracts/sbam_contracts/runs.py`): `pipeline-<project_id>`, `ingest-<document_version_id>`, `master-doc-<master_document_id>`, `build-<sub_skill_id>-<build_no>`. Namespace `sbam`. Task queues: `sbam-ingest`, `sbam-knowledge`, `sbam-llm`, `sbam-build`, `sbam-test`, `sbam-certify`. Workers: `worker-ingest`, `worker-knowledge`, `worker-llm`, `worker-build`, `worker-test`, `worker-certify`.

The `temporal` server image has no CLI. The `temporal-namespace` service (the `temporalio/admin-tools` image, with `TEMPORAL_ADDRESS=temporal:7233`) has it, so run the CLI through that service:

```bash
# laptop or test host: the Makefile's COMPOSE, written out (no make needed)
C="docker compose --env-file compose/.env -f compose/compose.yaml -f compose/compose.override.yaml"
T="$C run --rm --no-deps --entrypoint temporal temporal-namespace"
$T workflow list -n sbam
```

On a deployed VM the compose files come from the release folder: take `/opt/sbam/releases/$(cat /opt/sbam/releases/current)` and use the overlay order of `compose()` in `scripts/deploy.sh` (`--env-file /etc/sbam/<env>.env --env-file <release>/release.env -f <release>/compose/compose.yaml -f <release>/compose/compose.deploy.yaml`, then the profile and `compose.<env>.yaml` files). Put that in `C` instead.

The Temporal UI is on `127.0.0.1:${TEMPORAL_UI_PORT:-8233}` (service `temporal-ui`; reach it over Netbird on a VM), namespace `sbam`.

## Diagnosis

1. **Is Temporal itself up?** `$C ps temporal temporal-ui worker-ingest worker-knowledge worker-llm worker-build worker-test worker-certify`. A worker that is restarting or unhealthy is the usual cause.
2. **Is anything polling the queue?** `$T task-queue describe -n sbam --task-queue sbam-build` (swap the queue). No pollers means the worker that serves that queue is down (`SBAM_QUEUES` of each worker in `compose/compose.yaml`).
3. **Find the run.** The workbench shows the run id on the stage; `GET /api/v1/projects/{p}/runs/{run_id}` returns the mirror row. Then in Temporal: `$T workflow describe -n sbam --workflow-id build-<sub_skill_id>-<build_no>` and `$T workflow show -n sbam --workflow-id <id>` (the last events: a pending activity with its attempts, or a signal the workflow waits for). When search attributes are on, filter the list, for example `$T workflow list -n sbam --query "ExecutionStatus='Running' AND ProjectId='<project_id>'"` (`temporal-namespace` creates `TenantId`, `ProjectId`, `SbamWorkflowId`, `SkillId`, `SbamStage`).
4. **Why is the activity not finishing?** Read the log of the worker that serves the queue: `$C logs --tail=200 worker-build`. Common causes and their pages: a model call failing, `openrouter-outage.md`; tests blocked, `sandbox-host.md` (a Sub-Skill in `TESTING_BLOCKED` is waiting, not stuck); a scan failing, `clamav-failure.md`; a full disk, `disk-full.md`; a registry preflight, `builds-recovery.md`.
5. **Is it waiting for a person?** A build workflow waits for `retry`, `cancel` or a repository answer (signals in `server/contracts/sbam_contracts/build.py`); the pipeline waits for `sow_approved`, `generate` or `rebuild_subskills` (`server/workers/sbam_workers/pipeline/project_pipeline.py`). Ask the pipeline: `$T workflow query -n sbam --workflow-id pipeline-<project_id> --type current_stage` (also `status` and `build_schedule`). Waiting for a person is not a fault.
6. **Does the mirror disagree with Temporal?** The mirror (`temporal_runs`) is repaired by `sbam_workers.mirror.reconcile` for rows left `RUNNING`. Compare `workflow describe` with the API's run row before acting.

## Fix

Work from the least to the most destructive. Do not skip a step.

1. **Restart the worker that serves the queue:** `$C restart worker-build`. Running activities get 120 s to finish (`bootstrap.DRAIN`); a cancelled activity is retried by the new worker. Check the queue has pollers again (Diagnosis 2).
2. **Use the product's own recovery:** the FDE's Retry for a Sub-Skill (`POST /api/v1/projects/{p}/workflows/{w}/sub-skills/{sub}/retry`), Rebuild (`POST .../workflows/{w}/rebuild`), retry of a document (`POST .../documents/{id}/retry`), or a held patch decision (`.../held-patch/accept` or `/reject`). These send the right signal with an `Idempotency-Key`; prefer them to a raw signal.
3. **Raw signal**, only for a workflow the API cannot reach, platform on-call only: `$T workflow signal -n sbam --workflow-id <id> --name retry` (or `cancel`).
4. **Terminate** is the last resort, platform on-call only: `$T workflow terminate -n sbam --workflow-id <id> --reason "<ticket>"`. It ends the run without cleanup, and the run row can lag until the reconciler repairs it. Do not terminate `pipeline-<project_id>` without telling the project's FDE, then start the next step through the product. Record the ticket, the workflow id and the reason in the incident note.

Never edit workflow code to unstick a run: replay would break (AGENTS.md golden rules). A code fix ships behind `workflow.patched` and passes the replay tests (`.github/workflows/replay.yml`).

## Verification

- The queue has pollers; the pending activity completes or the run reaches a terminal state; the alert clears (`sbam-temporal-schedule-to-start` needs p95 below 120 s; `sbam-build-stage-stuck` clears when the stage changes).
- The workbench shows the next stage, and `GET /api/v1/projects/{p}/runs/{run_id}` agrees with `workflow describe`.
- After a worker or deploy problem, `curl -s http://127.0.0.1:${API_PORT:-8000}/health/ready` answers 200.

## Escalation

Platform owner (D3: pipeline and workers). If `temporal` will not start or its `temporal-schema` job fails, escalate to platform on-call; restoring from backup is `backup-restore.md`.

## Drill (open)

Not run. Proposal for staging: stop `worker-build` while a build runs, confirm the alert fires, bring the worker back, confirm the build resumes without a manual signal. Record the date, who ran it and the result in the release PR.
