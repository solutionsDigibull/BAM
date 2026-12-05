# Controlled GitHub canary: exact plan for owner approval (nothing below has been done)

Goal: prove the self-hosted path on REAL GitHub jobs without touching the required checks, existing workflows or branch protection, and without repository-wide routing.

## What is prepared locally
* `.github/workflows/ci-canary.yml`: `workflow_dispatch` only (never push/PR), inputs `use_self_hosted` (default **false**) and `scenario`. Jobs: `profile-xs|s|m|l` (each asserts vCPU and RAM of the runner it got: proves profile matching), `artifact-and-cache` + `artifact-read` (artifact round trip, checksum verified), `failing-job` and `timeout-job` (`continue-on-error`, must fail / be killed by `timeout-minutes: 2`), `cancel-me` (scenario `cancel`). All actions are the SHA-pinned ones already used by the repo.
* Controller + profile labels + governor: installed release `7fa6bc66` plus the changes committed after it (see the closeout report for the release that must be installed before activation).

## Preconditions (owner)
1. (Historical: the personal-repository plan was abandoned; the canary ran on `solutionsDigibull/BAM` with one-commit `canary/*` branches, now deleted.) D1 reviews `.github/**` changes.
2. Repository settings (runbook "Owner actions" 3): approval for all outside collaborators, read-only default workflow permissions.
3. Confirm the canary is dispatched on the pushed branch of the fork, where no branch protection applies.

## Steps
| # | Action | Check | Rollback |
|---|---|---|---|
| 1 | install release; `touch state/PAUSE`; `systemctl enable --now sbam-ci-controller` | `status.json`: `held` = paused, no VM starts | `systemctl disable --now sbam-ci-controller` |
| 2 | `gh workflow run ci-canary.yml --ref <branch> -f use_self_hosted=false` | hosted fallback green (baseline) | none needed |
| 3 | remove `state/PAUSE`; dispatch with `use_self_hosted=true` | the four `profile-*` jobs pass (CPU/RAM assertions), artifact round trip passes, `failing-job` failed, `timeout-job` ended by timeout | `touch state/PAUSE` |
| 4 | dispatch `scenario=cancel` with `use_self_hosted=true`; `gh run cancel <id>` after the job starts | the VM is gone within ~30 s (`ci-vmctl active`), runner deleted (`gh api .../actions/runners`) | PAUSE |
| 5 | verify destruction: no `sbam-ci-<node>-*` runner left, no `/srv/data/ci/jobs/*`, ledger rows ended, `hostcap.py leases` empty, `sbam-ci.slice` memory ~0 | | `ci-vmctl gc` |
| 6 | run the self-hosted dispatch twice more; compare cache/install times in the logs | cache behaviour recorded | |
| 7 | the routing variable stays UNSET: existing workflows keep running on `ubuntu-latest` | | n/a |

## Activation beyond the canary (separate approval, not part of this plan)
Per-job profile labels in the real workflows (done in the final integration branch: `runs-on` names the profile, the variable `CI_SELF_HOSTED` gates it), starting with xs/s jobs; `unit`, `rbac-idor`, `compose-smoke` stay hosted until their gates in the findings doc pass. Rollback at any point: delete the repository variable `CI_SELF_HOSTED` (every job returns to `ubuntu-latest` on its next run) and `touch state/PAUSE`.
