# Shared CI: operational handover (2026-12-05)

One page of "what is where". Detail lives in the linked documents. Evidence is **REAL** (observed on GitHub), **LOCAL** (this host, real VMs), **SIMULATED** (fake GitHub / unit tests), **UNTESTED**.

## 1. Releases
| What | Identifier | State |
|---|---|---|
| Installed on the host | release `bcf24ba21d12` (`/opt/digibull/ci/current`), files verified against git | installed; controller **disabled and inactive** |
| Tested by the real canary | `bcf24ba21d12` on `solutionsDigibull/BAM`, runs 47487850324, 47490814491, 47491036507, 47491321978, 47491609609 | REAL pass (`docs/ci-canary-acceptance.md`) |
| Integration branch for the company PR | `ci/self-hosted-integration` (local, cut from `dev` `ef9769a3`; CI paths only; routing off by default) | prepared, not pushed |
| Golden guest image | `golden-20261204T103047Z` is `current`; candidate `golden-20261205T045438Z-deps` (baked caches) preserved, **not promoted** | `docs/ci-cache-design.md` |
| Runner / Compose in guest | Actions runner 2.338.2, Compose 5.8.1 | `ci.env` |
After merging the PR, reinstall from the merge commit (`sudo bash ops/ci/install.sh`); rollback `--rollback` (earlier releases remain under `/opt/digibull/ci/releases`).

## 2. Repository and workflow configuration
Only `solutionsDigibull/BAM`. Routing variable `CI_SELF_HOSTED=true` (unset = everything hosted, identical to `dev`). Self-hosted jobs, each with its own profile label: **xs** secret-scan, hadolint, dependency-audit, bandit; **s** lint, contract-drift, temporal-replay. Hosted always: unit, api, compose-smoke, rbac-idor, types, image jobs, release, deploy, playwright. Required checks, branch protection and workflow permissions are untouched. Forks: workflow expression falls back to hosted and the controller refuses them (`CI_ALLOW_FORKS=0`). Exact merge/activation/rollback: `docs/ci-company-rollout.md`.
Credentials: company PAT `0400 sbam-ci-ctl` (Administration write, Actions read); the broad `gh` login is never used by the controller; no personal-repository credential exists any more.

## 3. Control (all on the host; `sudo`)
| Action | Command |
|---|---|
| Pause intake (jobs finish) | `touch /srv/data/ci/state/PAUSE`; resume `rm` it |
| Start / stop | `systemctl enable --now sbam-ci-controller` / `systemctl disable --now sbam-ci-controller` (stop leaves the VMs to their `RuntimeMaxSec`; `ci-vmctl gc` cleans) |
| Status | `cat /srv/data/ci/status/status.json`, `journalctl -u sbam-ci-controller`, `ci-vmctl active` |
| Kill one job | `ci-vmctl stop <id>` |
| Stop routing at once | delete the repository variable `CI_SELF_HOSTED` |
Activation limits for `ci.env`: `CI_PROFILES_FILE=/etc/digibull/ci-profiles.json`, `CI_MAX_JOBS=2`, `CI_ALLOW_FORKS=0`. Today's `ci.env` still has `CI_MAX_JOBS=1` and the legacy label; the change is rollout step 5.

## 4. Profiles and concurrency
| Label | vCPU / RAM | Jobs |
|---|---|---|
| `sbam-ci-xs` | 1 / 1 GiB | secret-scan, hadolint, dependency-audit, bandit |
| `sbam-ci-s` | 2 / 2 GiB | lint, contract-drift, temporal-replay (api measured, kept hosted) |
| `sbam-ci-m` | 4 / 4 GiB | not routed yet (types, image jobs measured) |
| `sbam-ci-l` | 4 / 8 GiB | not routed (playwright measured); 8 GiB is the ceiling and is not raised |
Initial concurrency 2. `sbam-ci.slice`: MemoryMax 10 GiB, MemoryHigh 9 GiB, no swap, CPU/IO weight 20. The controller refuses a configuration where `max jobs x (VM RAM + 256 MiB)` exceeds the slice. Admission also holds on low available memory, free disk, load and memory/IO pressure (PSI). Jobs queue on GitHub while held. Numbers: `docs/ci-profiling-findings.md`. REAL: each profile's size verified from inside real jobs; queueing with cap 2.

## 5. Monitoring and alerting
Metrics textfile `sbam_ci.prom` (node_exporter dir): `sbam_ci_job_vms_running`, `sbam_ci_admission_held`, `sbam_ci_controller_last_tick_timestamp_seconds`, `sbam_ci_job_dirs`, `sbam_ci_data_free_bytes`, `sbam_ci_golden_image_age_seconds`. **No alert rules are installed.** Recommended (not done): controller tick older than 120 s while enabled; `job_vms_running` above the cap or `job_dirs` non-zero when idle for 30 min; `admission_held` for over 1 h; data free below 80 GiB; any kernel OOM line mentioning `sbam-ci`.
Read-only collectors now running (bounded): `swapwatch` (24 h from 2026-12-05 10:57 IST, `/srv/data/ci/logs/swapwatch.log`) and `hostcap-shadow` (7 d, `/srv/data/ci/logs/hostcap-shadow.jsonl`).
Swap finding so far (not final): one swap-out of 290 MiB at 11:24 IST with **0 CI VMs** and 33 GiB page cache; the swapped pages belong to idle developer-VM QEMU processes and a Node server. No CI-attributable swap event has been logged. Final harvest after 2026-12-06 11:00 IST: `sudo grep -c '^===' /srv/data/ci/logs/swapwatch.log`; keep the log.

## 6. Failure recovery and rollback
Controller crash or restart mid-job: REAL (two VMs kept running, re-adopted, scheduling continued). Cancel from GitHub: REAL (VMs gone in about 24 s). Timeout: REAL (`timeout-minutes` shows as `cancelled`). Cleanup after every run: 0 runners, 0 VMs, 0 job directories. Failure table and procedures: `docs/runbooks/ci-runbook.md`. Rollback: variable, PAUSE, `install.sh --rollback`, revert the merge. SIMULATED only: node crash and network partition on hardware.

## 7. Remaining security gates
1. Real fork-PR refusal test (`docs/ci-fork-refusal-test.md`): **not run**; fork workloads stay forbidden.
2. Owner GitHub settings (outside-collaborator approval, read-only workflow permissions): owner action.
3. PAT is a long-lived repository-scoped token; a GitHub App is the stronger identity (not built).
4. `sbam-ci-release` (trusted release label) stays refused by `ci-vmctl`; deploy workflows never self-hosted.
5. Guest sshd hardening at the next image rebuild.
6. Public exposure of the earlier personal-repository push is **not recallable by branch deletion**; owner decision on a GitHub Support removal request (owner-held record, deliberately not published).

## 8. Server 2 relocation
Needs: `/dev/kvm`, a separate PAT, own `ci.env` (repo, paths, DNS allow, floors), own `capacity.json`, golden image rebuilt from the checksummed base (about 10 min), `acceptance.sh` and `acceptance_github.py` passing, then two controllers briefly (first-come, each capped), PAUSE on node 1, remove its token. Design and node ids: `docs/ci-multinode-design.md`, `docs/ci-integration-plan.md` (stage 10). No controller redesign needed. UNTESTED on real second hardware.

## 9. HostCap integration status (ADR 0056, `docs/ci-hostcap-live-integration-plan.md`)
Done and unit-tested (40 tests): atomic leases, weighted fair queue, conservative backfill, nested guest accounting, non-borrowable/borrowable floors, lease reconciliation, crash reaping, emergency/reclaim limited to preemptible CI, read-only observation commands, observe-only adapter mode. Running now: S0 shadow collector. Not done (owner approval): S1 adapters in Cube/dev-VM start paths, S2 floors enforced, S3 fail-closed for production admissions, S4 emergency timer; the controller does not use HostCap on the host yet (`CI_CAPACITY_CMD` unset). No existing workload was restarted, throttled or limited.

## 10. Open items and owners
BAM test defects #1436-#1439 (unassigned, forwarded). Cache not promoted (one measured pair: -7 s of 137 s, +1.25 GB; repeat 3 pairs before any decision). `unit`, `api`, `compose-smoke`, `rbac-idor` stay hosted.
