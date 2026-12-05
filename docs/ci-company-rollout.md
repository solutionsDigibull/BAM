# Company rollout procedure (`solutionsDigibull/BAM`): merge, activation, rollback

Status: **prepared, nothing below is done.** The real GitHub canary on this repository passed (`docs/ci-canary-acceptance.md`). This branch (`ci/self-hosted-integration`) is cut from `dev` and carries only CI paths; with the repository variable unset every workflow behaves exactly as `dev` does today.
Approval gates marked **[APPROVAL]** need the repository / server owner; nothing here changes branch protection, required checks, default workflow permissions or repository-wide routing without it.

## What the branch changes
* `.github/workflows`: five workflows get per-job routing (`ci.yml`: lint, secret-scan, hadolint; `audit.yml`: dependency-audit; `sast.yml`: bandit; `contracts.yml`: contract-drift; `replay.yml`: temporal-replay). `runs-on` becomes `vars.CI_SELF_HOSTED == 'true' && <not a fork PR> && ["self-hosted","sbam-ci-<profile>"] || 'ubuntu-latest'`. Job names (= required-check names), triggers, permissions, timeouts and steps are unchanged. `ci-canary.yml` (push on `canary/**` only, `contents: read`) is the re-validation harness; D1 may drop it.
* Profiles: **xs** secret-scan, hadolint, dependency-audit, bandit; **s** lint, contract-drift, temporal-replay.
* Stays hosted, unchanged: `unit` (hang + vitest failure not explained), `api` (744 s of a 900 s budget, tests with non-deterministic ids), `compose-smoke` (exceeds 8 GiB), `rbac-idor` (single process 1,725-1,974 s), `types`, image-scan, release-manifest, smoke-gate, playwright-smoke, sandbox-runner, deploy, deploy-env, prereqs, close-issues. m/l profiles are not routed yet.
* `ops/ci`, `ops/capacity` (controller, helper, installer, nft, units, HostCap, swapwatch), ADR 0055/0056, `docs/ci-*`, the runbook, unit tests for controller and governor. No production workload is touched.

## Steps
| # | Step | Owner | Check | Rollback |
|---|---|---|---|---|
| 1 | Open the PR from `ci/self-hosted-integration` into `dev` ("[CI] Self-hosted runners: per-job profile routing, off by default"); required checks run hosted; D1 reviews `.github/**` | CI workstream, D1 | all required checks green; diff shows only the five workflows plus `ci-canary.yml` under `.github/` | close the PR |
| 2 | **[APPROVAL]** merge into `dev` through the normal PR path (not done by this workstream) | repository owner | `dev` required checks green on the merge commit; no job ran self-hosted (variable unset) | revert the merge commit |
| 3 | Owner settings: Actions > General: fork PR workflows "Require approval for all outside collaborators"; workflow permissions read-only; "create and approve PRs" off. Read back with `gh api repos/solutionsDigibull/BAM/actions/permissions/workflow` | repository owner | API read in the PR | revert the settings |
| 4 | PAT scope check: the installed PAT is repository-specific with Administration write and Actions read only (a GitHub App is the stronger identity) | repository owner | `gh api` with the token against `actions/runners` returns 200, `contents` write returns 403 | rotate the token |
| 5 | Persist the activation limits in `/etc/digibull/ci.env`: `CI_PROFILES_FILE=/etc/digibull/ci-profiles.json`, `CI_MAX_JOBS=2`, `CI_ALLOW_FORKS=0` (template `ops/ci/ci-canary.env.example`); `sudo bash ops/ci/install.sh` from the merge commit; `sudo touch /srv/data/ci/state/PAUSE`; `sudo systemctl enable --now sbam-ci-controller` | CI workstream | `status.json` held = paused; process environment shows 2 jobs, forks refused, profile file | `sudo systemctl disable --now sbam-ci-controller`; remove the three lines |
| 5b | HostCap ledger (already live on the host, see the handover): the release install keeps `/etc/tmpfiles.d/digibull-capacity.conf` and the group in step, enables `hostcap-ledger-init.timer`; check `python3 ops/capacity/hostcap.py report` shows `ledger.trusted_for_admission: true`. **Governed CI admission** (`CI_CAPACITY_CMD`, needs `/etc/digibull/capacity.json` reviewed by the server owner from `ops/capacity/capacity.shadow.json`) is NOT part of activation: it is HostCap stage S2 and needs its own approval | CI workstream; server owner for S2 | report output; with the ledger untrusted CI would be refused, never admitted | leave `CI_CAPACITY_CMD` unset |
| 6 | **[APPROVAL]** fork boundary: owner confirms the GitHub settings of step 3 (layer L1 in `docs/ci-fork-security-review.md`) and either the isolated private-repository dry-run test (`docs/ci-fork-refusal-test.md`) passed or the owner accepts layers L3-L5 without it; fork workloads stay excluded either way | repository owner | review document layers all VERIFIED/confirmed | n/a |
| 7 | **[APPROVAL]** set the repository variable `CI_SELF_HOSTED=true`, then `sudo rm /srv/data/ci/state/PAUSE` | repository owner | one green day on `dev` and on same-repository PRs; queue time acceptable; `sbam_ci_job_vms_running` never above 2; no OOM kill | **delete the variable** (all jobs hosted from the next run) and `touch state/PAUSE` |
| 8 | Extend to `types`, image jobs (profile m) or `api` only after their gates (`docs/ci-open-defects.md`, findings doc) and a new approval | server owner, D1 | per job gate | revert that job's `runs-on` |
| 9 | HostCap live stages S0-S4 only with separate approval (`docs/ci-hostcap-live-integration-plan.md`) | server owner | per stage | per stage |

## Fork refusal (gate for step 7)
Seven layers, none sufficient alone (`docs/ci-fork-security-review.md`): GitHub settings, the `runs-on` expression (not a boundary: a fork edits its own workflow), the controller's `trust_of` (event allow-list, fail-closed fork detection), a runner-theft guard (a refused queued job that a runner could take holds minting for that label), VM isolation with egress filter, read-only tokens/no secrets, and optionally an organization runner group restricted to named workflows. A real fork test is prepared as a private, isolated, dry-run instance (`docs/ci-fork-refusal-test.md`); it is not run yet.

## Rollback in one line each
* Routing: delete the repository variable `CI_SELF_HOSTED`.
* Intake: `sudo touch /srv/data/ci/state/PAUSE` (running jobs finish), or `sudo systemctl stop sbam-ci-controller`.
* Release: `sudo bash ops/ci/install.sh --rollback`.
* Code: revert the merge commit.

Digest verification: the installed files in `/opt/digibull/ci/current/` must equal `git show <release>:<path>` for every file under `ops/ci` and `ops/capacity` (the release id is the short commit printed by `install.sh`).
