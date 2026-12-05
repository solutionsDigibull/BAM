# Shared CI: integration plan

State today: [acceptance report](ci-acceptance-report.md). Operation: [runbook](runbooks/ci-runbook.md). Decision: [ADR 0055](adr/0055-shared-ci-runners.md), [ADR 0056](adr/0056-host-capacity-governance.md).
Each stage has an entry condition, an exit gate that is a command or an observable, an owner, and a rollback. Do not start a stage before the previous gate passes.

| # | Stage | Owner | Entry | Exit gate | Rollback |
|---|---|---|---|---|---|
| 0 | **Done**: execution plane, controller, installer, acceptance, benchmark, reports (local commits, nothing pushed, controller stopped, routing off) | CI workstream | | `ops/ci/acceptance.sh` 45/45; `acceptance_github.py` 13/13 | none needed: nothing is active |
| 1 | **Publish the branch** | repository owner | review of branch `ci/self-hosted-integration` | PR to `dev` opened; PR reviewed (hot-file owners for `.github/**`: D1) | delete the branch |
| 2 | **Deploy HEAD, controller paused**: `sudo ops/ci/install.sh`; `touch /srv/data/ci/state/PAUSE`; `sudo systemctl start sbam-ci-controller` | CI workstream | stage 1; the installed release (`333487a1`) predates the controller hardening | `journalctl -u sbam-ci-controller` shows ticks and no errors; `status.json` `held` = "paused by the operator"; no VM starts | `systemctl stop sbam-ci-controller`; `install.sh --rollback` |
| 3 | **Owner settings on GitHub** (runbook "Owner actions" 3): approval for all outside collaborators, read-only workflow permissions | repository owner | | settings screenshot or API read in the PR | revert the settings |
| 4 | **Real-job acceptance on a test branch**: a workflow with `runs-on: [self-hosted, sbam-ci]` containing a passing job, a failing job, a job cancelled from the UI, and a job that sleeps past `CI_JOB_TIMEOUT_S` (use a lowered value on the test run); remove PAUSE | CI workstream | stage 2, 3 | the four rows "BLOCKED" in the acceptance report turn VERIFIED with evidence; no runner or VM left; fork PR from a second account is refused in the controller log | `touch state/PAUSE`; delete the test branch |
| 5 | **First real BAM job**: with `CI_SELF_HOSTED` unset the merged workflows run exactly as `dev` did; the first self-hosted run is the one-day activation in `docs/ci-company-rollout.md` | CI workstream with D1 | stage 4 | the `unit` job passes on the VM; record its `memory peak`, duration, disk use; size `CI_VM_MEM_MB`, `CI_MAX_JOBS` from them (benchmark report, "Safe concurrency") | do not set the variable |
| 6 | **Switch routing**: repository variable `CI_SELF_HOSTED` = `true` (per-job profile labels live in the workflows) | repository owner | stage 5; a week of green runs on the branch | required checks green on `dev` for a day; queue time acceptable | **delete the variable** (all jobs return to `ubuntu-latest` on the next run) |
| 7 | **Sandbox tests through CubeSandbox**: `cube_keys.py add ci-runtime developer`, store as a repository secret for those jobs only | D2 (CubeSandbox owner) | stage 5 | the sandbox-runtime/egress tests pass from a CI job via the gateway; `max_live` for `ci-runtime` is 2 | remove the principal and the secret |
| 8 | **Resource governance (ADR 0056 v3)**: `hostcap.py` is shipped in the release. Steps: `hostcap.py detect`, write `/etc/digibull/capacity.json` from `capacity.example.json` (floors from `hostcap.py report`, not guesses); `/etc/digibull/ci-profiles.json` is installed from the example; create the lease directory (tmpfiles `d /run/digibull/capacity 0775 root sbam-ci-ctl`); set `CI_CAPACITY_CMD="python3 /opt/digibull/ci/current/ops/capacity/hostcap.py"` and `CI_PROFILES_FILE` in `ci.env`; restart the controller. The CubeSandbox and dev-VM owners then call `hostcap acquire|run` for their guests (nested sandboxes with `--parent`). **Verified in an isolated acceptance run (see report); never run under the controller user against real GitHub jobs** | CI workstream, then each runtime owner | stage 2 | `hostcap.py check` OK; an oversized request queues with the reason in `status.json`; leases and tickets appear and vanish with VMs and GitHub jobs; the controller user can write the lease directory; unit stability gate (findings doc) passed | delete the `CI_CAPACITY_CMD` and `CI_PROFILES_FILE` lines, restart the controller |
| 8b | **Controlled canary** (`ci-canary.yml`, exact steps and rollback in `docs/ci-canary-plan.md`): (as run: one-commit branches on `solutionsDigibull/BAM`) dispatch with `use_self_hosted=false` then `true`, cancel scenario, destruction checks | repository owner approves the push; CI workstream runs it | stage 2, 3, 8 | profile jobs assert their runner size; failed/timeout jobs end with the VM destroyed; no runner/lease/VM left | `touch state/PAUSE`; disable the controller |
| 8c | **Canary on `solutionsDigibull/BAM`**: DONE 2026-12-05, see `docs/ci-canary-acceptance.md` (the earlier personal-repository plan was abandoned, record in `docs/ci-publication-audit.md`) | repository owner, CI workstream | stage 8b | see report | canary branches deleted |
| 9 | **Release publication path** (`sbam-ci-release`) | owner decision | an approved registry credential path and environment | not scheduled | stays refused by `ci-vmctl` |
| 10 | **Second server** | infrastructure | node 2 installed with the same release | node 2 passes `acceptance.sh` and `acceptance_github.py`; its own PAT; its own capacity file | pause and remove node 2's token; node 1 unaffected |

## Second-server relocation (no controller redesign)

What is host-specific is exactly: `/etc/digibull/ci.env` (repository, labels, paths, `CI_DNS_ALLOW`, VM size, admission floors, slice ceiling), the golden image (rebuilt
per node from a checksummed base), the PAT (one per node), and `capacity.json`. The controller, `ci-vmctl`, the nft template and the units contain no host literals
(`ops/migration/portability-check.sh` is the gate). To move the workload: install and accept on node 2; run both controllers briefly (each mints runners with random names,
whichever sees a queued job first takes it; `CI_MAX_JOBS` per node bounds each); `touch state/PAUSE` on node 1; remove node 1's token. A node-specific label (for example
`sbam-ci-gpu`) is one more entry in `CI_LABELS` on the node that has the hardware. Node 2 needs `/dev/kvm` (preflight checks it) and a host resolver address for `CI_DNS_ALLOW`.

## Risks that remain open (and who holds them)

| Risk | Why it remains | Holder |
|---|---|---|
| Public repository: self-hosted runners are discouraged by GitHub for public repositories | fork code is kept off this hardware by default (`CI_ALLOW_FORKS=0`, workflow routing falls back to hosted runners); the settings that complete the protection are owner actions (stage 3) | repository owner |
| PAT with repository-administration scope | stored 0400 for the controller user only; a GitHub App with the same permissions is the stronger identity | repository owner |
| Real jobs may need more than the synthetic workload | unmeasured until stage 5 | CI workstream |
| CPU contention behaviour (weight 20 against 100) unmeasured at saturation | benchmark never saturated the host | CI workstream (add a saturation test at stage 5) |
| Other runtimes not yet under the shared budget | ADR 0056 is advisory for them until their owners adopt it | each runtime owner |
