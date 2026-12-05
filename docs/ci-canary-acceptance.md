# Canary acceptance on `solutionsDigibull/BAM` (2026-12-05): REAL GitHub results

Supersedes the earlier personal-repository canary plan (record: `docs/ci-publication-audit.md`) (that PAT could not register runners there, and the instruction changed to the company repository). Evidence: `docs/evidence/ci-2026-12-05/canary-run1`, `canary-run2-cold` (invalid run kept), `canary-run3-cold`, `canary-run4-warm`, `canary-run5-recovery-cancel`. Legend: **REAL** = observed on GitHub with real runners; **LOCAL** = host; **NOT TESTED** listed at the end.

## Setup (REAL/LOCAL)
* Release `bcf24ba21d12` installed (digest comparison of every `ops/ci` and `ops/capacity` file against `git show HEAD:path`: no difference). Same company token and `ci.env`; a TEMPORARY systemd drop-in added `CI_PROFILES_FILE`, `CI_MAX_JOBS=2`, `CI_ALLOW_FORKS=0`. Controller started PAUSED; verified from the process environment: repo `solutionsDigibull/BAM`, profiles file, 2 jobs, forks refused; slice MemoryMax 10 GiB, MemoryHigh 9.0 GiB, swap 0, CPUWeight 20.
* One new branch per run, `canary/runN-*-selfhosted`, each ONE commit on top of the current company `dev` adding only `ci-canary.yml` and `.github/canary/*` (3 files, not the 681-file CI branch). Only the `ci-canary` workflow triggered on these pushes.
* No merge, no change to `dev`/`main`, branch protection, variables, secrets or settings. the routing variable unset.

## Results
| Check | Result | Run |
|---|---|---|
| Profile matching and runner sizing (real runner, job asserts its own CPU/RAM) | **REAL pass**: xs 1 vCPU / 967 MiB, s 2 / 1,974, m 4 / 3,921, l 4 / 7,947, all `self-hosted`, names `sbam-ci-<node>-<job>` | 47487850324 |
| Scheduling / queueing | **REAL**: 8 jobs, cap 2 concurrent; the others stayed `queued` on GitHub and started as slots freed (controller held "concurrency cap") | 47487850324 |
| Successful execution; artifact upload and download between two self-hosted jobs, checksum verified | **REAL pass** | 47487850324 |
| Expected failure (`exit 1`) | **REAL**: job `failure`, run unaffected (`continue-on-error`) | 47487850324 |
| Timeout (`timeout-minutes: 2`, `sleep 600`) | **REAL**: GitHub reports the job `cancelled` (not `failure`), VM destroyed | 47487850324 |
| Cleanup | **REAL/LOCAL**: after every run 0 runners registered (API), 0 VMs, 0 job directories; 0 kernel OOM kills in the window | all |
| Controller recovery | **REAL**: controller restarted while two VMs ran; both jobs continued, the controller re-adopted them and kept scheduling | 47491609609 |
| Cancellation from GitHub (`gh run cancel` while jobs ran) | **REAL**: run `cancelled`, both VMs gone within ~24 s of the request, runners deleted | 47491609609 |
| Unrelated jobs cannot use the runners | **REAL (observational)**: during the canary other workflows ran on branch PRs in the same repository; the controller started VMs only for the five canary run ids (log), none for any other run. **LOCAL**: only `ci-canary` requests `sbam-ci-*` labels | log |
| Untrusted fork workflows | **NOT TESTED on GitHub** (needs a second account); LOCAL unit tests and `CI_ALLOW_FORKS=0` |  |

## Baked dependency cache (REAL, same workflow steps as `ci.yml`: setup-uv, pnpm/action-setup, setup-node with cache, `make install`)
| | cold golden (run 3) | baked candidate (run 4) |
|---|---|---|
| `make install` | 33 s | 14 s |
| whole job | 137 s | 130 s |
| baked directories present before setup | none | uv 1,709 MB, pnpm 975 MB, node 225 MB |
| guest disk used at end | 7,418 MB | 8,667 MB (+1.25 GB) |
| GitHub cache service | pnpm cache hit in both | same |
The workflow's `make install` used the baked directories (the 19 s gain; uv path and pnpm store are the actions' defaults under `/home/runner`). But the end-to-end gain is about 7 s (5 %) from ONE pair, dominated by setup-uv/setup-node and GitHub's own cache restore, which the baked image does not replace; the baked lock ref was older than current `dev` (pnpm lock changed: partial invalidation, still correct). **Decision: not promoted.** `current` was pointed at the candidate for run 4 only and restored to `golden-20261204T103047Z` (verified). Repeat 3 pairs and drop `enable-cache` for uv/pnpm in the jobs before reconsidering.
Run 2 (47490814491) concluded `failure` from my instrumentation (no `bc` in the guest, `du` exit code), install itself passed; kept.

## End state
Controller disabled and inactive; drop-in and `ci-canary.env` removed; company configuration unchanged; golden current restored; no VM, runner, lease or job directory left; read-only `swapwatch` still running (24 h cap, no swap events logged yet). The five `canary/*` branches (tips e36a3dd8, 2e7ace11, fbaa10db, 47f1894d, e58ce993) were deleted on 2026-12-05 after verifying no PR or run depended on them (`docs/ci-publication-audit.md`). Raw evidence for these runs is kept on the host only (not published).

## NOT TESTED / remaining
Fork-PR refusal on GitHub; node-crash and network-partition on hardware (simulated only); concurrent coincident peaks with real BAM load during real GitHub jobs; the real `unit`/`compose-smoke`/`rbac-idor` jobs (stay hosted; defects in `docs/ci-open-defects.md`); repository-wide routing (not activated).
